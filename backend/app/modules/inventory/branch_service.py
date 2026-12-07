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
from app.models import Branch, Medicine, MedicineBatch, Sale, StockMovement, StockTransfer, User, WorkSession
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
                # the branch's own ETA identity, so the settings screen can show and release the device (#1727)
                "eta_branch_code": getattr(b, "eta_branch_code", "") or "",
                "eta_pos_serial": getattr(b, "eta_pos_serial", "") or "",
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
    data = payload.model_dump()
    data["eta_pos_serial"] = (data.get("eta_pos_serial") or "").strip()
    data["eta_branch_code"] = (data.get("eta_branch_code") or "").strip()
    if data["eta_pos_serial"]:
        holder = db.query(Branch).filter(Branch.eta_pos_serial == data["eta_pos_serial"]).first()
        if holder:
            raise ApiError(400, "eta_serial_taken",
                           f"جهاز ETA ده مسجّل على فرع «{holder.name_ar or holder.name_en}».")
    b = Branch(**data)
    db.add(b)
    db.flush()
    log_audit(db, "BRANCH_CREATED", "branch", str(b.id), f"Added branch {b.name_en}", user=current_user)
    db.commit()
    return {"id": b.id, "code": b.code}


def branch_overview(db: Session, branch_id: int) -> dict:
    """Owner view of one branch: sales today and last 30 days, stock by medicine (lowest first),
    items below minimum, units expiring within 60 days, active staff and who is on now."""
    b = db.query(Branch).filter(Branch.id == branch_id).first()
    if not b:
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    since = today_start - timedelta(days=29)

    def sales(lo):
        r = db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id)).filter(
            Sale.branch_id == b.id, Sale.status == "completed", Sale.created_at >= lo).first()
        return {"total": money_float(D(r[0] or 0)), "invoices": int(r[1] or 0)}

    # boxes, the loose tablets of opened boxes, and the two together: the same measure the valuation, the reorder rule
    # and the low-stock alert use, so the branch page cannot show a shelf as empty while the alert says it has stock
    _per_box, tablets_sql = _tablets_sql()
    stock_rows = (
        db.query(Medicine, func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(MedicineBatch.loose_units), 0),
                 func.coalesce(func.sum(tablets_sql), 0))
        .join(MedicineBatch, MedicineBatch.medicine_id == Medicine.id)
        .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
        .group_by(Medicine.id)
        .all()
    )
    stock_rows = [(m, int(boxes), int(loose), int(tabs)) for m, boxes, loose, tabs in stock_rows]
    stock_rows = sorted(stock_rows, key=lambda r: (r[3], r[0].id))  # lowest real stock first, not lowest boxes
    # below the minimum in the same unit the minimum is set in: min_stock boxes worth of tablets
    below_min = [r for r in stock_rows if r[3] <= (r[0].min_stock or 0) * tablets_per_box(r[0])]
    expiring = (
        db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(MedicineBatch.loose_units), 0),
                 func.coalesce(func.sum(tablets_sql), 0))
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active",
                MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=60))
        .first()
    )
    on_now = (
        db.query(WorkSession).options(joinedload(WorkSession.user))
        .filter(WorkSession.branch_id == b.id, WorkSession.status == "open").all()
    )
    return {
        "branch": {"id": b.id, "name_en": b.name_en, "name_ar": b.name_ar, "code": b.code, "is_main": b.is_main, "is_active": b.is_active,
                   "address": b.address, "phone": b.phone, "manager_name": b.manager_name},
        "sales_today": sales(today_start),
        "sales_30d": sales(since),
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


def release_eta_serial(db: Session, current_user: User, branch_id: int) -> dict:
    """Hand a branch's ETA device serial back, as an explicit action by the branch that holds it (#1727).

    A device genuinely moves between branches, so the record has to show a release rather than a silent steal: the
    other branch cannot take the serial while it is held, and this is the only way it becomes free."""
    with WRITE_LOCK:
        b = db.query(Branch).filter(Branch.id == branch_id).with_for_update().first()
        if not b:
            raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
        released = (b.eta_pos_serial or "").strip()
        if not released:
            raise ApiError(400, "eta_serial_not_held", "الفرع ده مش ماسك جهاز ETA أصلاً.")
        b.eta_pos_serial = ""
        log_audit(db, "ETA_SERIAL_RELEASED", "branch", str(b.id), f"released {released}", user=current_user)
        db.commit()
        db.refresh(b)
        return {"id": b.id, "released": released, "eta_pos_serial": b.eta_pos_serial}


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
    if data.get("eta_pos_serial") is not None:
        data["eta_pos_serial"] = (data["eta_pos_serial"] or "").strip()
        if data["eta_pos_serial"]:
            holder = (db.query(Branch)
                      .filter(Branch.eta_pos_serial == data["eta_pos_serial"], Branch.id != b.id).first())
            if holder:
                # one device, one branch: two branches on one serial submit as one POS, which ETA reads as one device
                raise ApiError(400, "eta_serial_taken",
                               f"جهاز ETA ده مسجّل على فرع «{holder.name_ar or holder.name_en}». "
                               f"الفرع اللي ماسكه لازم يسلّمه الأول من إعدادات الفرع.")
    if data.get("eta_branch_code") is not None:
        data["eta_branch_code"] = (data["eta_branch_code"] or "").strip()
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
                db.execute(update(MedicineBatch).where(MedicineBatch.id == dest_batch.id).values(quantity=MedicineBatch.quantity + take_qty))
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
                    db.execute(update(MedicineBatch).where(MedicineBatch.id == dest_batch.id).values(quantity=MedicineBatch.quantity + take_qty))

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
        # This purge cannot be undone, so take a full restorable snapshot first. No snapshot, no delete.
        try:
            from app.modules.platform.backups import create_backup_file
            backup_name = create_backup_file().name
        except Exception:
            raise ApiError(500, "branch_delete_backup_failed", "المسح اتلغى: معرفناش ناخد نسخة احتياطية قبل المسح. محدش اتأثر.")
        try:
            counts = _purge_rows(db, _branch_scope_rows(db, b.id))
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
