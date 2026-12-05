"""Stock transfers that travel: the source branch ships (stock leaves its shelves at once), the destination confirms
receipt (stock lands on its shelves), or the source cancels and the units go back. The older one-step transfer in
`branch_service.create_stock_transfer` is unchanged."""
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.access import require_own_branch
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import has_role
from app.core.security import log_audit
from app.models import BatchRecall, BatchRecallItem, Branch, Medicine, MedicineBatch, StockMovement, StockTransfer, StockTransferLine, User
from app.models.base import local_now
from app.modules.inventory.recall_service import is_recalled
from app.schemas import StockTransferCreate
from app.shared.services import allocate_fefo_batches, atomic_deduct_batch, ledger_row, next_sequence_number, movement_cost


def _pour(db: Session, branch_id: int, medicine_id: int, line: StockTransferLine, qty: int) -> MedicineBatch:
    """Add `qty` of a shipped batch to a branch: into the matching batch, or a new one with the same number and expiry.
    A lot under an open recall that was shipped before the recall opened lands quarantined ('recalled', and listed on the
    recall so closing it with 'release' frees it), never as sellable stock."""
    recall = None
    if is_recalled(db, medicine_id, line.batch_number):
        recall = db.query(BatchRecall).filter(
            BatchRecall.status == "open", BatchRecall.medicine_id == medicine_id,
            func.lower(BatchRecall.batch_number) == (line.batch_number or "").strip().lower(),
        ).first()
    status = "recalled" if recall else "active"
    same_lot = (
        MedicineBatch.medicine_id == medicine_id,
        MedicineBatch.branch_id == branch_id,
        MedicineBatch.batch_number == line.batch_number,
        MedicineBatch.expiry_date == line.expiry_date,
        MedicineBatch.status == status,  # never pour stock into a disposed or returned batch
    )
    dest = db.query(MedicineBatch).filter(*same_lot).first()
    if dest:
        # add in SQL, not on the object: a stale read here (another worker's sale or receipt committed between
        # this transaction's read and its write) would otherwise overwrite that stock with an absolute number
        db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(quantity=MedicineBatch.quantity + qty))
    else:
        dest = MedicineBatch(
            medicine_id=medicine_id, branch_id=branch_id, supplier_id=line.supplier_id, batch_number=line.batch_number,
            manufacture_date=line.manufacture_date, expiry_date=line.expiry_date, quantity=qty, initial_quantity=qty,
            purchase_price=line.purchase_price, selling_price=line.selling_price, status=status,
        )
        db.add(dest)
        try:
            with db.begin_nested():  # savepoint: losing this race must not sink the whole receive
                db.flush()
        except IntegrityError:
            # another worker received the same lot first (the unique active-lot index fired): pour into that row.
            # The block means their transaction committed, so the row is visible to a fresh read now.
            db.expunge(dest)  # the pending insert stays queued otherwise and re-fails at commit
            dest = db.query(MedicineBatch).filter(*same_lot).one()
            db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(quantity=MedicineBatch.quantity + qty))
    if recall:
        item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall.id, BatchRecallItem.batch_id == dest.id).first()
        if item:
            db.execute(update(BatchRecallItem).where(BatchRecallItem.id == item.id).values(quantity=BatchRecallItem.quantity + qty))
        else:
            db.add(BatchRecallItem(recall_id=recall.id, batch_id=dest.id, branch_id=branch_id, quantity=qty))
    return dest


def _serialize(t: StockTransfer) -> dict:
    return {
        "id": t.id,
        "transfer_number": t.transfer_number,
        "status": t.status,
        "from_branch_id": t.from_branch_id,
        "from_branch_en": t.from_branch.name_en if t.from_branch else "",
        "from_branch_ar": t.from_branch.name_ar if t.from_branch else "",
        "to_branch_id": t.to_branch_id,
        "to_branch_en": t.to_branch.name_en if t.to_branch else "",
        "to_branch_ar": t.to_branch.name_ar if t.to_branch else "",
        "medicine_id": t.medicine_id,
        "medicine_name_en": t.medicine.name_en if t.medicine else "",
        "medicine_name_ar": t.medicine.name_ar if t.medicine else "",
        "quantity": t.quantity,
        "notes": t.notes,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "closed_at": t.closed_at.isoformat() if t.closed_at else None,
        "batches": [
            {"batch_number": ln.batch_number, "expiry_date": ln.expiry_date.isoformat() if ln.expiry_date else None, "quantity": ln.quantity}
            for ln in t.lines
        ],
    }


def _load(db: Session, transfer_id: int) -> StockTransfer:
    t = db.query(StockTransfer).filter(StockTransfer.id == transfer_id).with_for_update(of=StockTransfer).first()
    if not t:
        raise ApiError(404, "transfer_not_found", "Transfer not found.")
    return t


def ship(db: Session, current_user: User, payload: StockTransferCreate) -> dict:
    if payload.from_branch_id == payload.to_branch_id:
        raise ApiError(400, "transfer_same_branch", "Source and destination branch must be different.")
    require_own_branch(current_user, payload.from_branch_id)  # you can only send from your own branch
    if not db.query(Medicine).filter(Medicine.id == payload.medicine_id).first():
        raise ApiError(404, "medicine_not_found", "Medicine not found.")  # not a misleading 'insufficient stock'
    for bid in (payload.from_branch_id, payload.to_branch_id):
        br = db.query(Branch).filter(Branch.id == bid).first()
        if not br:
            raise ApiError(404, "branch_not_found", "Branch not found.")
        if not br.is_active:
            raise ApiError(400, "transfer_branch_inactive", "Cannot transfer from or to an inactive branch.")
    with WRITE_LOCK:
        try:
            allocs = allocate_fefo_batches(db, payload.medicine_id, payload.from_branch_id, payload.quantity)
        except ValueError as exc:
            raise ApiError(400, "stock_insufficient", str(exc))
        number = f"TR-{clock.today().year}-{next_sequence_number(db, 'transfer', start_at=100):04d}"
        first = allocs[0][0]
        t = StockTransfer(
            transfer_number=number, from_branch_id=payload.from_branch_id, to_branch_id=payload.to_branch_id,
            medicine_id=payload.medicine_id, from_batch_id=first.id, batch_number=first.batch_number,
            expiry_date=first.expiry_date, quantity=payload.quantity, status="in_transit", notes=payload.notes,
            created_by=current_user.id,
        )
        db.add(t)
        db.flush()
        for batch, take in allocs:
            try:
                atomic_deduct_batch(db, batch.id, take)
            except ValueError as exc:
                raise ApiError(409, "stock_insufficient", str(exc))
            db.add(StockTransferLine(
                transfer_id=t.id, from_batch_id=batch.id, supplier_id=batch.supplier_id, batch_number=batch.batch_number,
                manufacture_date=batch.manufacture_date, expiry_date=batch.expiry_date, quantity=take,
                purchase_price=batch.purchase_price, selling_price=batch.selling_price,
            ))
            db.add(StockMovement(
                medicine_id=payload.medicine_id, batch_id=batch.id, branch_id=payload.from_branch_id, movement_type="transfer_out",
                **ledger_row(batch.medicine, -take), **movement_cost(batch.purchase_price, batch.medicine), reason=f"Transfer {number} shipped", user_id=current_user.id,
            ))
        log_audit(db, "STOCK_TRANSFER_SHIPPED", "transfer", number, f"Shipped {payload.quantity} units of med #{payload.medicine_id}", user=current_user)
        db.commit()
        return {"id": t.id, "transfer_number": number, "status": "in_transit"}


def receive(db: Session, current_user: User, transfer_id: int) -> dict:
    with WRITE_LOCK:
        t = _load(db, transfer_id)
        require_own_branch(current_user, t.to_branch_id)  # only the destination (or the owner) confirms receipt
        if t.status != "in_transit":
            raise ApiError(400, "transfer_not_in_transit", f"This transfer is '{t.status}', not in transit.")
        for ln in t.lines:
            dest = _pour(db, t.to_branch_id, t.medicine_id, ln, ln.quantity)
            db.add(StockMovement(
                medicine_id=t.medicine_id, batch_id=dest.id, branch_id=t.to_branch_id, movement_type="transfer_in",
                **ledger_row(dest.medicine, ln.quantity), **movement_cost(ln.purchase_price, dest.medicine), reason=f"Transfer {t.transfer_number} received", user_id=current_user.id,
            ))
        t.status = "completed"
        t.closed_by = current_user.id
        t.closed_at = local_now()
        log_audit(db, "STOCK_TRANSFER_RECEIVED", "transfer", t.transfer_number, f"Received {t.quantity} units", user=current_user)
        db.commit()
        return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


def cancel(db: Session, current_user: User, transfer_id: int) -> dict:
    with WRITE_LOCK:
        t = _load(db, transfer_id)
        require_own_branch(current_user, t.from_branch_id)  # the sender takes the goods back
        if t.status != "in_transit":
            raise ApiError(400, "transfer_not_in_transit", f"This transfer is '{t.status}', not in transit.")
        for ln in t.lines:
            back = _pour(db, t.from_branch_id, t.medicine_id, ln, ln.quantity)
            db.add(StockMovement(
                medicine_id=t.medicine_id, batch_id=back.id, branch_id=t.from_branch_id, movement_type="transfer_in",
                **ledger_row(back.medicine, ln.quantity), **movement_cost(ln.purchase_price, back.medicine), reason=f"Transfer {t.transfer_number} cancelled, returned", user_id=current_user.id,
            ))
        t.status = "cancelled"
        t.closed_by = current_user.id
        t.closed_at = local_now()
        log_audit(db, "STOCK_TRANSFER_CANCELLED", "transfer", t.transfer_number, f"Cancelled, {t.quantity} units returned", user=current_user)
        db.commit()
        return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


def in_transit(db: Session, current_user: User, limit: int, offset: int) -> list:
    q = db.query(StockTransfer).options(
        joinedload(StockTransfer.from_branch), joinedload(StockTransfer.to_branch), joinedload(StockTransfer.medicine),
        joinedload(StockTransfer.lines),
    ).filter(StockTransfer.status == "in_transit")
    if not has_role(current_user, "admin") and current_user.branch_id:
        q = q.filter((StockTransfer.from_branch_id == current_user.branch_id) | (StockTransfer.to_branch_id == current_user.branch_id))
    rows = q.order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc()).offset(offset).limit(limit).all()
    return [_serialize(t) for t in rows]
