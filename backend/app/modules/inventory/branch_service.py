"""Branches and stock transfers between them (rules, queries, transactions; HTTP routes are in `api/branches.py`)."""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.concurrency import if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import is_owner
from app.core.security import log_audit
from app.models import (
    Branch,
    Customer,
    CustomerPayment,
    Medicine,
    MedicineBatch,
    PurchaseOrder,
    Sale,
    StockMovement,
    StockTransfer,
    Supplier,
    SupplierCreditNote,
    SupplierPayment,
    User,
    WorkSession,
)
from app.schemas import BranchCreate, BranchUpdate, StockTransferCreate
from app.shared.services import (
    D,
    allocate_fefo_batches,
    atomic_deduct_batch,
    ledger_row,
    money_float,
    next_sequence_number,
    movement_cost,
    tablets_per_box,
)

DELETED_CODE_PREFIX = "~deleted~"
_BRANCH_EDITABLE = ("name_en", "name_ar", "code", "address", "phone", "manager_name", "is_active")


def _tablets_sql():
    """SQL for how many tablets a batch holds: whole boxes at the medicine's pack plus the opened box's loose tablets.

    The same rule as tablets_per_box() + loose_units everywhere else, stated once so the branch's totals, its expiring
    total and its lowest list cannot drift apart from the valuation, the reorder rule and the low-stock alert."""
    per_box = func.coalesce(Medicine.strips_per_box, 1) * func.coalesce(Medicine.tablets_per_strip, 1)
    return per_box, MedicineBatch.quantity * per_box + func.coalesce(MedicineBatch.loose_units, 0)


def branch_etag(b: Branch) -> str:
    return make_etag(b, _BRANCH_EDITABLE)


def list_branches(db: Session, current_user: User) -> list:
    today = clock.today()
    bq = db.query(Branch).filter(~Branch.code.like(DELETED_CODE_PREFIX + "%"))  # deleted branches stay hidden
    if not is_owner(current_user) and current_user.branch_id:
        bq = bq.filter(Branch.id == current_user.branch_id)  # other branches' sales are not shown
    branches = bq.order_by(Branch.is_main.desc(), Branch.id.asc()).all()
    out = []
    for b in branches:
        sales_sum = (
            db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id))
            .filter(Sale.branch_id == b.id, Sale.status == "completed")
            .first()
        )
        _per_box, tablets_sql = _tablets_sql()
        stock = (
            db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(tablets_sql), 0))
            .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
            .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
            .first()
        )
        out.append(
            {
                "id": b.id,
                "name_en": b.name_en,
                "name_ar": b.name_ar,
                "code": b.code,
                "address": b.address,
                "phone": b.phone,
                "manager_name": b.manager_name,
                "is_main": b.is_main,
                "is_active": b.is_active,
                "etag": branch_etag(b),
                "total_sales": money_float(D(sales_sum[0] or 0)),
                "total_transactions": int(sales_sum[1] or 0),
                "active_stock_units": int(stock[0] or 0),  # whole boxes
                "active_stock_tablets": int(stock[1] or 0),  # boxes x pack + loose tablets: the stock measure everywhere else
            }
        )
    return out


def create_branch(db: Session, current_user: User, payload: BranchCreate) -> dict:
    code = payload.code.strip()
    if db.query(Branch).filter(func.lower(Branch.code) == code.lower()).first():
        raise ApiError(400, "branch_code_taken", "كود الفرع مستخدم بالفعل.")
    b = Branch(**payload.model_dump())
    db.add(b)
    db.flush()
    log_audit(db, "BRANCH_CREATED", "branch", str(b.id), f"Added branch {b.name_en}", user=current_user)
    db.commit()
    return {"id": b.id, "code": b.code}


def _branch_or_404(db: Session, branch_id: int) -> Branch:
    b = db.query(Branch).filter(Branch.id == branch_id).first()
    if not b:
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
    return b


def _branch_sales(db: Session, branch_id: int, since: datetime) -> dict:
    """Completed invoices from `since` on: how much and how many. A cancelled or open invoice is not a sale."""
    r = db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id)).filter(
        Sale.branch_id == branch_id, Sale.status == "completed", Sale.created_at >= since).first()
    return {"total": money_float(D(r[0] or 0)), "invoices": int(r[1] or 0)}


def _branch_stock(db: Session, branch_id: int, today) -> tuple[list, list]:
    """The branch's stock, one row per medicine as (medicine, boxes, loose tablets, tablets), lowest real stock
    first, and the ones at or below their minimum. Boxes, the loose tablets of opened boxes and the two together are
    the same measure the valuation, the reorder rule and the low-stock alert use, so the branch page cannot show a
    shelf as empty while the alert says it has stock."""
    _per_box, tablets_sql = _tablets_sql()
    rows = (
        db.query(Medicine, func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(MedicineBatch.loose_units), 0),
                 func.coalesce(func.sum(tablets_sql), 0))
        .join(MedicineBatch, MedicineBatch.medicine_id == Medicine.id)
        .filter(MedicineBatch.branch_id == branch_id, MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
        .group_by(Medicine.id)
        .all()
    )
    rows = [(m, int(boxes), int(loose), int(tabs)) for m, boxes, loose, tabs in rows]
    rows = sorted(rows, key=lambda r: (r[3], r[0].id))  # lowest real stock first, not lowest boxes
    # below the minimum in the same unit the minimum is set in: min_stock boxes worth of tablets
    below_min = [r for r in rows if r[3] <= (r[0].min_stock or 0) * tablets_per_box(r[0])]
    return rows, below_min


def _branch_expiring(db: Session, branch_id: int, today) -> tuple:
    """Boxes, loose tablets and tablets in this branch that expire within the next 60 days."""
    _per_box, tablets_sql = _tablets_sql()
    return (
        db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(MedicineBatch.loose_units), 0),
                 func.coalesce(func.sum(tablets_sql), 0))
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(MedicineBatch.branch_id == branch_id, MedicineBatch.status == "active",
                MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=60))
        .first()
    )


def _branch_on_now(db: Session, branch_id: int) -> list:
    """The sessions still open in this branch, with the person they belong to."""
    return (
        db.query(WorkSession).options(joinedload(WorkSession.user))
        .filter(WorkSession.branch_id == branch_id, WorkSession.status == "open").all()
    )


def branch_overview(db: Session, branch_id: int) -> dict:
    """Owner view of one branch: sales today and last 30 days, stock by medicine (lowest first),
    items below minimum, units expiring within 60 days, active staff and who is on now."""
    b = _branch_or_404(db, branch_id)
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    since = today_start - timedelta(days=29)
    stock_rows, below_min = _branch_stock(db, b.id, today)
    expiring = _branch_expiring(db, b.id, today)
    on_now = _branch_on_now(db, b.id)
    return {
        "branch": {"id": b.id, "name_en": b.name_en, "name_ar": b.name_ar, "code": b.code, "is_main": b.is_main, "is_active": b.is_active,
                   "address": b.address, "phone": b.phone, "manager_name": b.manager_name},
        "sales_today": _branch_sales(db, b.id, today_start),
        "sales_30d": _branch_sales(db, b.id, since),
        "stock": {
            "medicines": len(stock_rows),
            # each number says what it counts: whole boxes, the opened boxes' loose tablets, and the two together
            "units": sum(r[1] for r in stock_rows), "unit": "box",
            "loose_units": sum(r[2] for r in stock_rows), "loose_unit": "tablet",
            "tablets": sum(r[3] for r in stock_rows), "tablet_unit": "tablet",
            "below_min": len(below_min),
            "expiring_60d_units": int(expiring[0] or 0), "expiring_60d_loose_units": int(expiring[1] or 0),
            "expiring_60d_tablets": int(expiring[2] or 0),
            "lowest": [{"medicine_id": m.id, "name_en": m.name_en, "name_ar": m.name_ar,
                        "units": boxes, "loose_units": loose, "tablets": tabs,
                        "min_stock": m.min_stock or 0, "min_stock_tablets": (m.min_stock or 0) * tablets_per_box(m)}
                       for m, boxes, loose, tabs in (below_min or stock_rows)[:8]],
        },
        "staff": {
            "active": db.query(User).filter(User.branch_id == b.id, User.is_active == True).count(),
            "on_now": [{"user_id": w.user_id, "name_en": w.user.full_name_en, "name_ar": w.user.full_name_ar, "since": w.started_at.isoformat()} for w in on_now if w.user],
        },
    }


def update_branch(db: Session, current_user: User, branch_id: int, payload: BranchUpdate, if_match: Optional[str]) -> dict:
    # lock the row (PostgreSQL) so the tag check and the write are one step; the process lock covers SQLite
    with WRITE_LOCK:
        return _update_branch_locked(branch_id, payload, db, current_user, if_match)


def _update_branch_locked(branch_id, payload, db, current_user, if_match):
    b = db.query(Branch).filter(Branch.id == branch_id).with_for_update().first()
    if not b:
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
    if not if_match_ok(if_match, branch_etag(b)):
        raise ApiError(412, "branch_changed_elsewhere", "الفرع اتعدّل من شخص تاني بعد ما فتحته. حدّث الصفحة وجرّب تاني.")
    data = payload.model_dump(exclude_unset=True)
    if data.get("code") is not None:
        data["code"] = data["code"].strip()
        if db.query(Branch).filter(func.lower(Branch.code) == data["code"].lower(), Branch.id != b.id).first():
            raise ApiError(400, "branch_code_taken", "كود الفرع مستخدم بالفعل.")
    if data.get("is_active") is False and b.is_active:
        if b.is_main:
            raise ApiError(400, "branch_main_cannot_deactivate", "لا يمكن إيقاف الفرع الرئيسي.")
        if not db.query(Branch).filter(Branch.is_active == True, Branch.id != b.id).count():
            raise ApiError(400, "branch_last_active", "لا يمكن إيقاف آخر فرع نشط.")
        staff = db.query(User).filter(User.branch_id == b.id, User.is_active == True).count()
        if staff:
            raise ApiError(400, "branch_has_staff", f"لا يمكن إيقاف فرع به {staff} موظف نشط. انقل الموظفين لفرع آخر أولاً.")
        # loose tablets of opened boxes are stock too: a branch holding only loose tablets still has stock.
        # Counted in tablets, through the same rule the branch page, the valuation and the low-stock alert use:
        # adding boxes to loose tablets printed 5 for 2 boxes of a 24-tablet pack plus 3 loose ones, which is 51.
        _per_box, tablets_sql = _tablets_sql()
        units = (
            db.query(func.coalesce(func.sum(tablets_sql), 0))
            .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
            .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active",
                    or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0))
            .scalar()
        )
        # stock on the road to or from this branch lands there on receipt or cancel: same refusal as deleting it
        on_road = db.query(StockTransfer).filter(
            StockTransfer.status == "in_transit", or_(StockTransfer.from_branch_id == b.id, StockTransfer.to_branch_id == b.id)).count()
        if on_road:
            raise ApiError(400, "branch_has_in_transit", f"لا يمكن إيقاف فرع به {on_road} تحويل في الطريق. استلم التحويلات أو الغيها أولاً.")
        if units:
            raise ApiError(400, "branch_has_stock", f"لا يمكن إيقاف فرع به مخزون ({int(units)} قرص). حوّل المخزون لفرع آخر أولاً.")
    changed = {k: v for k, v in data.items() if v is not None and getattr(b, k) != v}
    diff = "; ".join(f"{k}: {getattr(b, k)} -> {changed[k]}" for k in sorted(changed))
    for k, v in changed.items():
        setattr(b, k, v)
    if changed:
        log_audit(db, "BRANCH_UPDATED", "branch", str(b.id), f"Updated branch {b.name_en}: {diff}"[:2000], user=current_user,
                  severity="warning" if "is_active" in changed else "info")
    db.commit()
    return {"id": b.id, "code": b.code, "is_active": b.is_active, "changed": sorted(changed), "etag": branch_etag(b)}


def list_transfers(db: Session, current_user: User, limit: int, offset: int) -> list:
    tq = db.query(StockTransfer).options(
        joinedload(StockTransfer.from_branch),
        joinedload(StockTransfer.to_branch),
        joinedload(StockTransfer.medicine),
        joinedload(StockTransfer.creator),
    )
    if not is_owner(current_user) and current_user.branch_id:
        # staff see only the transfers that touch their own branch
        tq = tq.filter(or_(StockTransfer.from_branch_id == current_user.branch_id, StockTransfer.to_branch_id == current_user.branch_id))
    rows = tq.order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc()).offset(offset).limit(limit).all()
    return [
        {
            "id": t.id,
            "from_branch_id": t.from_branch_id,
            "to_branch_id": t.to_branch_id,
            "transfer_number": t.transfer_number,
            "from_branch_en": t.from_branch.name_en if t.from_branch else "",
            "from_branch_ar": t.from_branch.name_ar if t.from_branch else "",
            "to_branch_en": t.to_branch.name_en if t.to_branch else "",
            "to_branch_ar": t.to_branch.name_ar if t.to_branch else "",
            "medicine_name_en": t.medicine.name_en if t.medicine else "",
            "medicine_name_ar": t.medicine.name_ar if t.medicine else "",
            "batch_number": t.batch_number,
            "quantity": t.quantity,
            "status": t.status,
            "notes": t.notes,
            "created_by": t.creator.full_name_en if t.creator else "",
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]


def create_stock_transfer(db: Session, current_user: User, payload: StockTransferCreate) -> dict:
    if payload.unit == "tablet":
        # this one-step transfer pours whole boxes into the destination; loose tablets travel through the ship flow
        raise ApiError(400, "transfer_unit_unsupported", "الأقراص بتتنقل كتحويل مشحون، مش بتحويل مباشر.")
    if payload.from_branch_id == payload.to_branch_id:
        raise ApiError(400, "transfer_same_branch", "لازم فرع المصدر يختلف عن فرع الوجهة.")
    for bid in (payload.from_branch_id, payload.to_branch_id):
        br = db.query(Branch).filter(Branch.id == bid).first()
        if not br:
            raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
        if not br.is_active:
            raise ApiError(400, "transfer_branch_inactive", "لا يمكن التحويل من أو إلى فرع موقوف.")
    with WRITE_LOCK:
        try:
            allocs = allocate_fefo_batches(db, payload.medicine_id, payload.from_branch_id, payload.quantity)
        except ValueError as exc:
            raise ApiError(400, "stock_insufficient", str(exc))

        seq_val = next_sequence_number(db, "transfer", start_at=100)
        tr_number = f"TR-{clock.today().year}-{seq_val:04d}"

        for batch, take_qty in allocs:
            atomic_deduct_batch(db, batch.id, take_qty)
            same_lot = (
                MedicineBatch.medicine_id == payload.medicine_id,
                MedicineBatch.branch_id == payload.to_branch_id,
                MedicineBatch.batch_number == batch.batch_number,
                MedicineBatch.expiry_date == batch.expiry_date,
                MedicineBatch.status == "active",  # never pour stock into a disposed, returned or expired batch
            )
            dest_batch = db.query(MedicineBatch).filter(*same_lot).first()
            if dest_batch:
                # add in SQL, not on the object: a sale or receipt at the destination committed between this
                # transaction's read and its write would otherwise be overwritten with an absolute number
                # initial_quantity rises with the quantity: a second shipment of the same lot is another receipt,
                # not stock that left, and the expiry correction rule reads that comparison (#1790)
                db.execute(update(MedicineBatch).where(MedicineBatch.id == dest_batch.id).values(
                    quantity=MedicineBatch.quantity + take_qty,
                    initial_quantity=MedicineBatch.initial_quantity + take_qty))
            else:
                dest_batch = MedicineBatch(
                    medicine_id=payload.medicine_id,
                    branch_id=payload.to_branch_id,
                    supplier_id=batch.supplier_id,
                    batch_number=batch.batch_number,
                    manufacture_date=batch.manufacture_date,
                    expiry_date=batch.expiry_date,
                    quantity=take_qty,
                    initial_quantity=take_qty,
                    purchase_price=batch.purchase_price,
                    selling_price=batch.selling_price,
                    status="active",
                )
                db.add(dest_batch)
                try:
                    with db.begin_nested():  # savepoint: losing this race must not sink the whole transfer
                        db.flush()
                except IntegrityError:
                    # another worker poured the same lot first (the unique active-lot index fired): pour into that row.
                    # The block means their transaction committed, so the row is visible to a fresh read now.
                    db.expunge(dest_batch)  # the pending insert stays queued otherwise and re-fails at commit
                    dest_batch = db.query(MedicineBatch).filter(*same_lot).one()
                    db.execute(update(MedicineBatch).where(MedicineBatch.id == dest_batch.id).values(
                        quantity=MedicineBatch.quantity + take_qty,
                        initial_quantity=MedicineBatch.initial_quantity + take_qty))

            db.add(
                StockMovement(
                    medicine_id=payload.medicine_id,
                    batch_id=batch.id,
                    branch_id=payload.from_branch_id,
                    movement_type="transfer_out",
                    **ledger_row(batch.medicine, -take_qty),
                    **movement_cost(batch.purchase_price, batch.medicine),
                    reason=f"Transfer {tr_number} out",
                    user_id=current_user.id,
                )
            )
            db.add(
                StockMovement(
                    medicine_id=payload.medicine_id,
                    batch_id=dest_batch.id,
                    branch_id=payload.to_branch_id,
                    movement_type="transfer_in",
                    **ledger_row(batch.medicine, take_qty),
                    **movement_cost(batch.purchase_price, batch.medicine),
                    reason=f"Transfer {tr_number} in",
                    user_id=current_user.id,
                )
            )

        first_batch = allocs[0][0]
        transfer = StockTransfer(
            transfer_number=tr_number,
            from_branch_id=payload.from_branch_id,
            to_branch_id=payload.to_branch_id,
            medicine_id=payload.medicine_id,
            from_batch_id=first_batch.id,
            batch_number=first_batch.batch_number,
            expiry_date=first_batch.expiry_date,
            quantity=payload.quantity,
            status="completed",
            notes=payload.notes,
            created_by=current_user.id,
        )
        db.add(transfer)
        log_audit(db, "STOCK_TRANSFER", "transfer", tr_number, f"Transferred {payload.quantity} units of med #{payload.medicine_id}", user=current_user)
        db.commit()
        return {"status": "completed", "transfer_number": tr_number}


# Tables that are never purged with a branch: people, the audit trail (its tamper-evident chain covers branch_id)
# and the sessions the audit rows point to. The branch row itself stays as a hidden tombstone for the same reason.
_KEEP_TABLES = {"branches", "users", "audit_logs", "audit_chain_state", "work_sessions"}


def _branch_scope_rows(db: Session, branch_id: int) -> dict:
    """Primary keys, per table, of every row that belongs to the branch: rows with its branch_id and,
    following foreign keys, the rows that hang off them (sale items, batches, transfers and so on)."""
    from app.core.database import Base

    found: dict = {}
    for table in Base.metadata.sorted_tables:  # parents come before children
        if table.name in _KEEP_TABLES or len(table.primary_key.columns) != 1:
            continue
        pk = list(table.primary_key.columns)[0]
        conds = []
        for fk in table.foreign_keys:
            ref = fk.column.table.name
            if ref == "branches":
                conds.append(fk.parent == branch_id)
            elif ref in found and found[ref] and len(fk.column.table.primary_key.columns) == 1 and fk.column.primary_key:
                conds.append(fk.parent.in_(list(found[ref])))
        if not conds:
            continue
        rows = {r[0] for r in db.execute(select(pk).where(or_(*conds)))}
        if rows:
            found[table.name] = rows
    return found


def _purge_rows(db: Session, found: dict) -> dict:
    from app.core.database import Base

    counts = {}
    for table in reversed(Base.metadata.sorted_tables):  # children first
        ids = found.get(table.name)
        if not ids:
            continue
        pk = list(table.primary_key.columns)[0]
        ids = list(ids)
        for i in range(0, len(ids), 500):
            db.execute(delete(table).where(pk.in_(ids[i:i + 500])))
        counts[table.name] = len(ids)
    return counts


def _party_balances_losing_their_documents(db: Session, found: dict) -> list:
    """The parties whose balance the purge would leave less explained than it is now, as (kind, name, balance).

    A customer's or supplier's balance lives on the party row, not on the branch's documents, so deleting a branch
    deletes the invoices that explain a debt and leaves the debt standing (issue #1449). The purge is refused instead:
    forgiving money a party owes is the owner's decision on that party's own screen, not a side effect of deleting a
    branch. Only a purge that actually changes what explains the balance blocks it, so a balance that was already
    unexplained before the purge does not turn every delete of an unrelated branch into a refusal."""
    from app.modules.customers.account_service import unexplained_part
    from app.modules.purchasing.purchases_service import po_owed_value

    blocked: list = []
    sale_ids = list(found.get("sales") or ())
    pay_ids = list(found.get("customer_payments") or ())
    refs: set = set()
    customer_ids: set = set()
    if sale_ids:
        for cid, invoice in db.execute(select(Sale.customer_id, Sale.invoice_number).where(Sale.id.in_(sale_ids))).all():
            customer_ids.add(cid)
            refs.add(invoice)
    if pay_ids:
        for (cid,) in db.execute(select(CustomerPayment.customer_id).where(CustomerPayment.id.in_(pay_ids))).all():
            customer_ids.add(cid)
        refs |= {f"PAY-{i}" for i in pay_ids}
    customer_ids.discard(None)
    if customer_ids:
        for c in db.query(Customer).filter(Customer.id.in_(customer_ids)).all():
            before = unexplained_part(db, c)
            after = unexplained_part(db, c, purged_refs=frozenset(refs))
            if after != before:
                blocked.append(("customer", c.name_en or c.name_ar or f"#{c.id}", D(c.debt_balance)))

    po_ids = list(found.get("purchase_orders") or ())
    sp_ids = list(found.get("supplier_payments") or ())
    note_ids = list(found.get("supplier_credit_notes") or ())
    supplier_ids: set = set()
    per_supplier: dict = {}
    if po_ids:
        for po in db.query(PurchaseOrder).filter(PurchaseOrder.id.in_(po_ids)).all():
            supplier_ids.add(po.supplier_id)
            if po.status in ("received", "partial"):
                per_supplier[po.supplier_id] = per_supplier.get(po.supplier_id, D(0)) + po_owed_value(po)
    if sp_ids:
        for sp in db.query(SupplierPayment).filter(SupplierPayment.id.in_(sp_ids)).all():
            supplier_ids.add(sp.supplier_id)
            per_supplier[sp.supplier_id] = per_supplier.get(sp.supplier_id, D(0)) - D(sp.amount)
    if note_ids:
        for n in db.query(SupplierCreditNote).filter(SupplierCreditNote.id.in_(note_ids)).all():
            supplier_ids.add(n.supplier_id)
            per_supplier[n.supplier_id] = per_supplier.get(n.supplier_id, D(0)) - D(n.applied_amount)
    supplier_ids.discard(None)
    for s in db.query(Supplier).filter(Supplier.id.in_(supplier_ids)).all() if supplier_ids else []:
        if per_supplier.get(s.id, D(0)) != 0:  # the purge takes documents away and leaves the balance they explained
            blocked.append(("supplier", s.name_en or s.name_ar or f"#{s.id}", D(s.balance_due)))
    return blocked


def _party_balance_refusal(blocked: list) -> str:
    """The refusal a person can act on: who, how much, and where to go and settle it."""
    parts = []
    for kind, name, balance in blocked[:3]:
        parts.append(f"{'عميل' if kind == 'customer' else 'مورد'} {name} {money_float(balance):.2f} ج")
    more = f" وغيرهم {len(blocked) - 3}" if len(blocked) > 3 else ""
    return (f"لا يمكن مسح الفرع: أرصدة {len(blocked)} عميل/مورد مشروحة بفواتير أو دفعات هتتمسح مع الفرع"
            f" ({'، '.join(parts)}{more}). سدّد الرصيد أو اعمل تسوية من كشف حساب العميل أو المورد الأول، وبعدها امسح الفرع.")


def delete_branch(db: Session, current_user: User, branch_id: int, confirm: str) -> dict:
    """Admin deletes a branch together with its operational data (sales, purchases, stock, shifts, transfers).
    Medicines and people are untouched. The branch row stays hidden as a tombstone so the audit chain stays valid."""
    with WRITE_LOCK:
        b = db.query(Branch).filter(Branch.id == branch_id).with_for_update().first()
        if not b or b.code.startswith(DELETED_CODE_PREFIX):
            raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
        if b.is_main:
            raise ApiError(400, "branch_main_cannot_delete", "لا يمكن مسح الفرع الرئيسي.")
        typed = (confirm or "").strip().lower()
        if typed not in {b.name_en.strip().lower(), b.name_ar.strip().lower(), b.code.strip().lower()}:
            raise ApiError(400, "branch_delete_confirm_mismatch", "اكتب اسم الفرع بالظبط عشان تأكد المسح.")
        others = db.query(Branch).filter(Branch.id != b.id, Branch.is_active == True, ~Branch.code.like(DELETED_CODE_PREFIX + "%")).count()
        if not others:
            raise ApiError(400, "branch_last_active", "لا يمكن مسح آخر فرع نشط.")
        staff = db.query(User).filter(User.branch_id == b.id).count()
        if staff:
            raise ApiError(400, "branch_has_staff", f"لا يمكن مسح فرع به {staff} موظف. انقل الموظفين لفرع آخر أولاً.")
        on_road = db.query(StockTransfer).filter(
            StockTransfer.status == "in_transit", or_(StockTransfer.from_branch_id == b.id, StockTransfer.to_branch_id == b.id)
        ).count()
        if on_road:  # the purge would erase these shipments: units already left a shelf and would never land anywhere
            raise ApiError(400, "branch_has_in_transit", f"لا يمكن مسح فرع به {on_road} تحويل في الطريق. استلم التحويلات أو الغيها أولاً.")
        name, code = b.name_en, b.code
        found = _branch_scope_rows(db, b.id)
        blocked = _party_balances_losing_their_documents(db, found)
        if blocked:  # the balance would outlive the invoices that explain it, so nothing is deleted
            raise ApiError(400, "branch_has_party_balance", _party_balance_refusal(blocked))
        # This purge cannot be undone, so take a full restorable snapshot first. No snapshot, no delete.
        try:
            from app.modules.platform.backups import create_backup_file
            backup_name = create_backup_file().name
        except Exception:
            raise ApiError(500, "branch_delete_backup_failed", "المسح اتلغى: معرفناش ناخد نسخة احتياطية قبل المسح. محدش اتأثر.")
        try:
            counts = _purge_rows(db, found)
            b.code = f"{DELETED_CODE_PREFIX}{b.id}"
            b.name_en = b.name_ar = "(deleted)"
            b.address = b.phone = b.manager_name = ""
            b.is_active = False
            total = sum(counts.values())
            log_audit(db, "BRANCH_DELETED", "branch", str(b.id),
                      f"Deleted branch {name} ({code}) with {total} rows: {counts}; backup {backup_name}"[:2000], user=current_user, severity="critical")
            db.commit()
        except IntegrityError:
            db.rollback()
            raise ApiError(409, "branch_delete_blocked", "المسح اتلغى: فيه بيانات تانية مرتبطة بالفرع ومينفعش تتمسح. محدش اتأثر.")
    return {"id": branch_id, "deleted": True, "rows_deleted": total, "by_table": counts}
