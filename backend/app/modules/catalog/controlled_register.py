"""The controlled-drug register query and row shaping: which movements fall in scope, which rows the register cannot place, and one row as the register shows it."""

from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import Request, Response
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import role_of
from app.core.security import in_own_branch, log_audit
from app.models import Branch, ControlledDispensing, Medicine, Sale, SaleItem, StockMovement, User
from app.shared.services import sanitize_csv_cell


MOVEMENT_LABELS = {
    "purchase": "receipt", "return_supplier": "supplier_return", "sale": "sale", "refund": "customer_return",
    "stocktake": "count", "adjustment_in": "adjustment", "adjustment_out": "adjustment", "disposal": "disposal", "damage": "damage",
    "transfer_in": "transfer_in", "transfer_out": "transfer_out",
}


KIND_AR = {"receipt": "استلام", "supplier_return": "مرتجع مورد", "sale": "بيع", "customer_return": "مرتجع عميل",
           "count": "جرد", "adjustment": "تسوية", "disposal": "إتلاف", "damage": "تالف", "transfer_in": "تحويل وارد", "transfer_out": "تحويل صادر"}


CLASS_AR = {"narcotic": "مخدر", "psychotropic": "مؤثر عقلي"}


def _mask_national_id(value: Optional[str]) -> Optional[str]:
    """Last four digits only: enough to tell two patients apart, not enough to identify one."""
    if not value:
        return value
    return "*" * max(len(value) - 4, 0) + value[-4:]


def _register_period(date_from: Optional[date], date_to: Optional[date]) -> tuple:
    """The window as datetimes, refusing an inverted or an over-long period before anything is read."""
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if date_from and date_to and (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")
    lo = datetime.combine(date_from, time.min) if date_from else None
    # date.max + 1 day overflows (500); the last representable day has no upper bound to apply
    hi = datetime.combine(date_to + timedelta(days=1), time.min) if date_to and date_to < date.max else None
    return lo, hi


def _register_medicines(db: Session, medicine_id: Optional[int]) -> dict:
    """The controlled medicines in scope, by id: empty when the catalogue has none."""
    meds = db.query(Medicine).filter(Medicine.controlled_class != "")
    if medicine_id:
        meds = meds.filter(Medicine.id == medicine_id)
    return {m.id: m for m in meds.all()}


def _register_movements(db: Session, current_user: User, meds: dict, branch_id: Optional[int]):
    """The movements of those medicines in the reader's scope, or None when the reader sees no branch at all."""
    # A row the base-unit migration could not classify (units_per_box NULL) has an unknown unit: it stays out of the
    # tablet numbers and out of the running balance rather than being labelled tablets or converted with today's pack.
    q = db.query(StockMovement).filter(StockMovement.medicine_id.in_(meds), StockMovement.units_per_box.isnot(None))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    if not in_own_branch(current_user, None):
        # everyone but the owner sees his own branch only; an account tied to no branch sees nothing (never every branch)
        if current_user.branch_id is None:
            return None
        q = q.filter(StockMovement.branch_id == current_user.branch_id)
    return q


def _register_running(q):
    """Each movement with the running balance over the whole history of its medicine and branch."""
    # The running balance is a window sum over the whole history of each (medicine, branch); the date filter, the
    # count and the page are applied on top of it in SQL so only one page of rows is ever loaded.
    running = func.sum(StockMovement.quantity_change).over(
        partition_by=(StockMovement.medicine_id, StockMovement.branch_id),
        order_by=(StockMovement.created_at.asc(), StockMovement.id.asc()),
    ).label("balance_after")
    return q.with_entities(StockMovement.id.label("mid"), StockMovement.created_at.label("cat"), running).subquery()


def _register_base(db: Session, inner, meds: dict, lo, hi):
    """The dated rows: the window applied outside the running balance, and the register started at each flag."""
    flt = []
    if lo is not None:
        flt.append(inner.c.cat >= lo)
    if hi is not None:
        flt.append(inner.c.cat < hi)
    base = db.query(inner.c.mid, inner.c.balance_after).join(StockMovement, StockMovement.id == inner.c.mid).filter(*flt)
    # A medicine flagged as controlled after it had already been selling: the register starts at the flag, because the
    # sales made before it were ordinary sales, not dispensing, and listing them flags each one "missing prescription".
    # Filtered OUTSIDE the windowed subquery like the date window, so the running balance still accumulates over the
    # full history and the last balance keeps tying to the stock on hand.
    since = {mid: m.controlled_since for mid, m in meds.items() if m.controlled_since}
    if since:
        base = base.filter(or_(
            StockMovement.medicine_id.notin_(list(since)),
            *[and_(StockMovement.medicine_id == mid, inner.c.cat >= ts) for mid, ts in since.items()],
        ))
    return base


def _register_missing_only(db: Session, base):
    """Only the sale rows that left stock with no dispensing recorded."""
    # Sale rows that left stock with no dispensing recorded. Filtered OUTSIDE the windowed subquery: the
    # running balance must accumulate over full history before any row is dropped.
    disp_exists = db.query(ControlledDispensing.id).filter(
        ControlledDispensing.sale_id == StockMovement.reference_id,
        ControlledDispensing.medicine_id == StockMovement.medicine_id,
    ).exists()
    return base.filter(StockMovement.reference_type == "SALE", StockMovement.quantity_change < 0, ~disp_exists)


def _register_query(db: Session, current_user: User, medicine_id: Optional[int], branch_id: Optional[int],
                    date_from: Optional[date], date_to: Optional[date], missing_only: bool):
    """The period's controlled movements with running balances as one query, oldest first (viewer and export share it).

    Returns (meds by id, base query of (movement_id, balance_after), the windowed subquery); meds is empty when no
    controlled medicine exists.
    """
    lo, hi = _register_period(date_from, date_to)
    meds = _register_medicines(db, medicine_id)
    if not meds:
        return {}, None, None
    q = _register_movements(db, current_user, meds, branch_id)
    if q is None:
        return {}, None, None
    inner = _register_running(q)
    base = _register_base(db, inner, meds, lo, hi)
    if missing_only:
        base = _register_missing_only(db, base)
    return meds, base, inner


def _unknown_unit_rows(db: Session, current_user: User, meds: dict, medicine_id: Optional[int],
                       branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date]):
    """The rows the register cannot place, in the same scope as its entries: (count, up to 100 ids)."""
    q = db.query(StockMovement.id).filter(StockMovement.medicine_id.in_(meds), StockMovement.units_per_box.is_(None))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    if not in_own_branch(current_user, None):
        q = q.filter(StockMovement.branch_id == current_user.branch_id)
    if date_from:
        q = q.filter(StockMovement.created_at >= datetime.combine(date_from, time.min))
    if date_to and date_to < date.max:
        q = q.filter(StockMovement.created_at < datetime.combine(date_to + timedelta(days=1), time.min))
    since = {mid: m.controlled_since for mid, m in meds.items() if m.controlled_since}
    if since:
        q = q.filter(or_(StockMovement.medicine_id.notin_(list(since)),
                         *[and_(StockMovement.medicine_id == mid, StockMovement.created_at >= ts)
                           for mid, ts in since.items()]))
    ids = [i for (i,) in q.order_by(StockMovement.id.asc()).limit(100).all()]
    return len(ids), ids


def _entry_dict(mv, bal, med, d, mask_id: bool) -> dict:
    """One register row. `mask_id` hides the patient's full national ID from roles that count stock but never dispense."""
    return {
        "movement_id": mv.id,
        "at": mv.created_at.isoformat() if mv.created_at else None,
        "medicine_id": med.id,
        "medicine_name_en": med.name_en,
        "medicine_name_ar": med.name_ar,
        "controlled_class": med.controlled_class,
        "branch_id": mv.branch_id,
        "batch_id": mv.batch_id,
        "kind": MOVEMENT_LABELS.get(mv.movement_type, mv.movement_type),
        "quantity_change": mv.quantity_change,  # tablets, the smallest sellable unit
        "unit": "tablet",
        "units_per_box": mv.units_per_box,
        "balance_after": bal,
        "reference_type": mv.reference_type,
        "reference_id": mv.reference_id,
        "reason": mv.reason,
        "prescription_no": d.prescription_no if d else None,
        "patient_name": d.patient_name if d else None,
        "patient_national_id": (_mask_national_id(d.patient_national_id) if mask_id else d.patient_national_id) if d else None,
        "prescriber_name": d.prescriber_name if d else None,
        "prescriber_license": d.prescriber_license if d else None,
        "missing_prescription": bool(mv.reference_type == "SALE" and mv.quantity_change < 0 and d is None),
    }


def _entries_for_keys(db: Session, current_user: User, meds: dict, keys: list) -> list:
    """Resolve (movement_id, balance) keys into full register rows, dispensing details included."""
    bal_by_id = {k: b for k, b in keys}
    mvs = {m.id: m for m in db.query(StockMovement).filter(StockMovement.id.in_(list(bal_by_id))).all()} if bal_by_id else {}
    page = [(mvs[k], int(bal_by_id[k])) for k, _ in keys if k in mvs]
    sale_ids = {mv.reference_id for mv, _ in page if mv.reference_type == "SALE" and mv.reference_id}
    disp = {}
    if sale_ids:
        for d in db.query(ControlledDispensing).filter(ControlledDispensing.sale_id.in_(sale_ids)).all():
            disp[(d.sale_id, d.medicine_id)] = d
    # the inventory manager counts stock and does not dispense: he sees the movements, not the patient's full national ID
    mask_id = role_of(current_user) == "inventory_manager"
    out = []
    for mv, bal in page:
        d = disp.get((mv.reference_id, mv.medicine_id)) if mv.reference_type == "SALE" else None
        out.append(_entry_dict(mv, bal, meds[mv.medicine_id], d, mask_id))
    return out
