"""Stock transfers that travel: the source branch ships (stock leaves its shelves at once), the destination confirms
receipt (stock lands on its shelves), or the source cancels and the units go back. The older one-step transfer in
`branch_service.create_stock_transfer` is unchanged."""
from typing import Optional

from sqlalchemy import Integer, cast, func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.access import require_own_branch
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import can_see_profit, has_role
from app.core.security import log_audit
from app.models import BatchRecall, BatchRecallItem, Branch, Medicine, MedicineBatch, StockMovement, StockTransfer, StockTransferLine, User
from app.models.base import local_now
from app.modules.inventory.recall_service import is_recalled
from app.schemas import StockTransferCreate
from app.shared.pack_cost import pack_refusal
from app.shared.services import (
    D, allocate_fefo_batches, allocate_fefo_tablets, atomic_deduct_batch, deduct_tablets, ledger_row, ledger_tablets,
    money_float, movement_cost, next_sequence_number, tablets_per_box, unit_size,
)


def _loose_add(column, qty: int, pack: int):
    """(boxes to add, loose tablets left) for a tablet pour, against the row's own loose count.

    A full pack folds into a box (#1363). The numerator is made an exact multiple of the pack before dividing, so the
    quotient is a whole number whether the engine divides as integers or as numerics - Postgres rounds a CAST, which
    turned 25/30 into a whole box and 50/30 into two."""
    loose = func.coalesce(column, 0) + qty
    return cast((loose - loose % pack) / pack, Integer), loose % pack  # sql-arith-ok: numerator is made an exact multiple of the pack before dividing, so the quotient is whole on both dialects


def _sealed(qty: int, pack: int) -> tuple:
    """A tablet quantity split into whole boxes and the tablets left over. Full packs become boxes: a lot holding 25
    loose tablets that receives 5 more is one sealed box, not 30 loose tablets that no box sale can take (#1363)."""
    return qty // max(1, pack), qty % max(1, pack)


def _pour(db: Session, branch_id: int, medicine_id: int, line: StockTransferLine, qty: int, unit: str = "box",
          pack: Optional[int] = None) -> MedicineBatch:
    """Add `qty` of a shipped batch to a branch: into the matching batch, or a new one with the same number and expiry.
    A lot under an open recall that was shipped before the recall opened lands quarantined ('recalled', and listed on the
    recall so closing it with 'release' frees it), never as sellable stock."""
    recall = None
    if is_recalled(db, medicine_id, line.batch_number):
        recall = db.query(BatchRecall).filter(
            BatchRecall.status == "open", BatchRecall.medicine_id == medicine_id,
            func.lower(BatchRecall.batch_number) == (line.batch_number or "").strip().lower(),
        ).first()
    # the lot's own state travels with it, the way its expiry does: a lot that expired while it was in transit must
    # not land as sellable stock at the destination (#1790)
    source_status = "active"
    if line.from_batch_id:
        source = db.query(MedicineBatch).filter(MedicineBatch.id == line.from_batch_id).first()
        if source is not None:
            source_status = source.status or "active"
    status = "recalled" if recall else source_status
    if status == "active" and line.expiry_date and line.expiry_date <= clock.today():
        status = "expired"
    same_lot = (
        MedicineBatch.medicine_id == medicine_id,
        MedicineBatch.branch_id == branch_id,
        MedicineBatch.batch_number == line.batch_number,
        MedicineBatch.expiry_date == line.expiry_date,
        MedicineBatch.status == status,  # never pour stock into a disposed or returned batch
    )
    # tablets land as the destination's own loose tablets of that lot, sealed back into boxes as the packs fill
    tablets = unit == "tablet"
    if tablets and not pack:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
        pack = tablets_per_box(med) if med is not None else 1
    dest = db.query(MedicineBatch).filter(*same_lot).first()
    if dest:
        # add in SQL, not on the object: a stale read here (another worker's sale or receipt committed between
        # this transaction's read and its write) would otherwise overwrite that stock with an absolute number.
        # initial_quantity rises with it: a second shipment of the same lot is another receipt, not stock that left,
        # and the expiry correction rule reads that comparison (#1790).
        if tablets:
            # one statement: the full packs fold into boxes and the rest stays loose, off the row's own loose count
            boxes, loose_units = _loose_add(MedicineBatch.loose_units, qty, pack)
            db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(
                quantity=MedicineBatch.quantity + boxes, loose_units=loose_units,
                initial_quantity=MedicineBatch.initial_quantity + boxes))
        else:
            db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(
                quantity=MedicineBatch.quantity + qty, initial_quantity=MedicineBatch.initial_quantity + qty))
    else:
        boxes, loose_units = _sealed(qty, pack) if tablets else (qty, 0)
        dest = MedicineBatch(
            medicine_id=medicine_id, branch_id=branch_id, supplier_id=line.supplier_id, batch_number=line.batch_number,
            manufacture_date=line.manufacture_date, expiry_date=line.expiry_date,
            quantity=boxes, initial_quantity=boxes,
            loose_units=loose_units,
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
            if tablets:
                boxes, loose_units = _loose_add(MedicineBatch.loose_units, qty, pack)
                db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(
                    quantity=MedicineBatch.quantity + boxes, loose_units=loose_units,
                    initial_quantity=MedicineBatch.initial_quantity + boxes))
            else:
                db.execute(update(MedicineBatch).where(MedicineBatch.id == dest.id).values(
                    quantity=MedicineBatch.quantity + qty, initial_quantity=MedicineBatch.initial_quantity + qty))
    if recall:
        item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall.id, BatchRecallItem.batch_id == dest.id).first()
        if item:
            if tablets:
                # the item counts the quarantined lot in the batch's own units, so it folds packs the same way
                boxes, loose_units = _loose_add(BatchRecallItem.loose_units, qty, pack)
                db.execute(update(BatchRecallItem).where(BatchRecallItem.id == item.id).values(
                    quantity=BatchRecallItem.quantity + boxes, loose_units=loose_units))
            else:
                db.execute(update(BatchRecallItem).where(BatchRecallItem.id == item.id).values(quantity=BatchRecallItem.quantity + qty))
        elif tablets:
            boxes, loose_units = _sealed(qty, pack)
            db.add(BatchRecallItem(recall_id=recall.id, batch_id=dest.id, branch_id=branch_id, quantity=boxes,
                                   loose_units=loose_units))
        else:
            db.add(BatchRecallItem(recall_id=recall.id, batch_id=dest.id, branch_id=branch_id, quantity=qty))
    return dest


def transit_boxes(t: StockTransfer):
    """The transfer's own quantity as a box equivalent: a tablet transfer is that share of its medicine's box."""
    pack = tablets_per_box(t.medicine) if t.medicine is not None else 1
    return sum((D(ln.quantity) if (t.unit or "box") == "box" else D(ln.quantity) / D(pack or 1) for ln in t.lines), D(0))


def transit_value(t: StockTransfer):
    """What the goods on this transfer cost: each line at the purchase price it was shipped at."""
    pack = tablets_per_box(t.medicine) if t.medicine is not None else 1
    return sum(((D(ln.quantity) if (t.unit or "box") == "box" else D(ln.quantity) / D(pack or 1)) * D(ln.purchase_price or 0)
                for ln in t.lines), D(0))


def _serialize(t: StockTransfer, user=None) -> dict:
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
        "unit": t.unit or "box",
        # what the row is worth and how many boxes it comes to: the screen listed the transfer with no quantity and
        # no value, so nothing told a pharmacist what the missing stock valuation was made of (#2516)
        # three decimals, the same as the valuation's in_transit_units: a ten-tablet transfer of a thirty-tablet box
        # is a third of a box, and 0.33 next to the valuation's 0.333 is two answers for one number
        "quantity_boxes": round(float(transit_boxes(t)), 3),
        # cost, so it is the owner's to see: the valuation guards its cost figures the same way, and a transfer row
        # is not a back door to what the stock was bought for
        "value": money_float(transit_value(t)) if (user is None or can_see_profit(user)) else None,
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
        med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
        pack = tablets_per_box(med)
        tablets = payload.unit == "tablet"
        if tablets:
            # One tablet is only a tablet if the medicine says how many go in a box (#2567). A row saved with no
            # pack size stores 1/1, and shipping "one tablet" then takes a whole box off the shelf - so the movement
            # is refused with the same sentence the till uses, rather than converting at 1:1 in silence.
            try:
                unit_size(med, payload.unit)
            except ValueError as exc:
                raise ApiError(400, "quantity_invalid", pack_refusal(med, exc))
        try:
            if tablets:  # a lot's opened box goes first, then whole boxes are broken as needed
                allocs = allocate_fefo_tablets(db, med, payload.from_branch_id, payload.quantity)
            else:
                allocs = allocate_fefo_batches(db, payload.medicine_id, payload.from_branch_id, payload.quantity)
        except ValueError as exc:
            raise ApiError(400, "stock_insufficient", str(exc))
        number = f"TR-{clock.today().year}-{next_sequence_number(db, 'transfer', start_at=100):04d}"
        first = allocs[0][0]
        t = StockTransfer(
            transfer_number=number, from_branch_id=payload.from_branch_id, to_branch_id=payload.to_branch_id,
            medicine_id=payload.medicine_id, from_batch_id=first.id, batch_number=first.batch_number,
            expiry_date=first.expiry_date, quantity=payload.quantity, unit=payload.unit, status="in_transit",
            notes=payload.notes, created_by=current_user.id,
        )
        db.add(t)
        db.flush()
        for batch, take in allocs:
            try:
                if tablets:
                    deduct_tablets(batch, take, pack, db)
                else:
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
                # the ledger counts tablets whatever unit was shipped: a box transfer converts, a tablet transfer is
                # already in tablets
                **(ledger_tablets(batch.medicine, -take) if tablets else ledger_row(batch.medicine, -take)),
                **movement_cost(batch.purchase_price, batch.medicine), reason=f"Transfer {number} shipped", user_id=current_user.id,
            ))
        log_audit(db, "STOCK_TRANSFER_SHIPPED", "transfer", number, f"Shipped {payload.quantity} {payload.unit if payload.unit == 'box' else 'tablets'} of med #{payload.medicine_id}", user=current_user)
        db.commit()
        return {"id": t.id, "transfer_number": number, "status": "in_transit"}


def receive(db: Session, current_user: User, transfer_id: int) -> dict:
    with WRITE_LOCK:
        t = _load(db, transfer_id)
        require_own_branch(current_user, t.to_branch_id)  # only the destination (or the owner) confirms receipt
        if t.status != "in_transit":
            raise ApiError(400, "transfer_not_in_transit", f"This transfer is '{t.status}', not in transit.")
        pack = tablets_per_box(t.medicine)
        for ln in t.lines:
            dest = _pour(db, t.to_branch_id, t.medicine_id, ln, ln.quantity, t.unit, pack)
            db.add(StockMovement(
                medicine_id=t.medicine_id, batch_id=dest.id, branch_id=t.to_branch_id, movement_type="transfer_in",
                **(ledger_tablets(dest.medicine, ln.quantity) if t.unit == "tablet" else ledger_row(dest.medicine, ln.quantity)),
                **movement_cost(ln.purchase_price, dest.medicine), reason=f"Transfer {t.transfer_number} received", user_id=current_user.id,
            ))
        t.status = "completed"
        t.closed_by = current_user.id
        t.closed_at = local_now()
        log_audit(db, "STOCK_TRANSFER_RECEIVED", "transfer", t.transfer_number, f"Received {t.quantity} {(t.unit or 'box') if t.unit == 'box' else 'tablets'}", user=current_user)
        db.commit()
        return {"id": t.id, "transfer_number": t.transfer_number, "status": t.status}


def cancel(db: Session, current_user: User, transfer_id: int) -> dict:
    with WRITE_LOCK:
        t = _load(db, transfer_id)
        require_own_branch(current_user, t.from_branch_id)  # the sender takes the goods back
        if t.status != "in_transit":
            raise ApiError(400, "transfer_not_in_transit", f"This transfer is '{t.status}', not in transit.")
        pack = tablets_per_box(t.medicine)
        for ln in t.lines:
            back = _pour(db, t.from_branch_id, t.medicine_id, ln, ln.quantity, t.unit, pack)
            db.add(StockMovement(
                medicine_id=t.medicine_id, batch_id=back.id, branch_id=t.from_branch_id, movement_type="transfer_in",
                **(ledger_tablets(back.medicine, ln.quantity) if t.unit == "tablet" else ledger_row(back.medicine, ln.quantity)),
                **movement_cost(ln.purchase_price, back.medicine), reason=f"Transfer {t.transfer_number} cancelled, returned", user_id=current_user.id,
            ))
        t.status = "cancelled"
        t.closed_by = current_user.id
        t.closed_at = local_now()
        log_audit(db, "STOCK_TRANSFER_CANCELLED", "transfer", t.transfer_number, f"Cancelled, {t.quantity} {(t.unit or 'box') if t.unit == 'box' else 'tablets'} returned", user=current_user)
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
    return [_serialize(t, current_user) for t in rows]
