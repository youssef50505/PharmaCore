"""Stock ledger report: for each medicine, opening quantity, what came in and went out in the period by kind, and the
closing quantity, all from the stock movement history. When the period ends today it also shows the quantity on the
shelves now and the difference, so a movement that was never recorded (old data, direct database edits) is visible
instead of hidden. Tablets (the smallest sellable unit) only, no cost figures."""
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.security import in_own_branch
from app.models import Branch, Medicine, MedicineBatch, StockMovement, User
from app.shared.search import escape_like
from app.shared.services import tablets_per_box_expr

KINDS = {
    "received": ("purchase",),
    "sold": ("sale",),
    "customer_returned": ("refund",),
    "supplier_returned": ("return_supplier",),
    "counted": ("stocktake",),
    "adjusted": ("adjustment_in", "adjustment_out"),
    "disposed": ("disposal",),
    "transferred_in": ("transfer_in",),
    "transferred_out": ("transfer_out",),
}
_KNOWN = [t for ts in KINDS.values() for t in ts]


def _ledger_window(date_from: Optional[date], date_to: Optional[date], today: date) -> tuple[date, date, datetime, datetime]:
    """The period the report covers, and the half-open window its movements are read in."""
    date_to = date_to or today
    date_from = date_from or date_to.replace(day=1)
    if date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")  # same cap as the finance ledger
    lo = datetime.combine(date_from, time.min)
    hi = datetime.combine(date_to + timedelta(days=1), time.min)
    return date_from, date_to, lo, hi


def _ledger_branch(db: Session, current_user: User, branch_id: Optional[int]) -> Optional[int]:
    """The branch the report is read for: staff are held to their own, and a branch that is not one is refused."""
    if not in_own_branch(current_user, None) and current_user.branch_id is not None:
        branch_id = current_user.branch_id  # staff only see their own branch
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")
    return branch_id


def _movement_totals(db: Session, branch_id: Optional[int], medicine_id: Optional[int], lo: datetime, hi: datetime) -> dict:
    """Opening and per-kind movement totals for every medicine, summed in SQL.

    A row the base-unit migration could not classify keeps its stored number and keeps units_per_box NULL, so its
    unit is unknown. It is left out of the tablet columns rather than converted with today's pack (what #1204
    refused to guess), and it is counted instead so the owner sees how many rows the ledger cannot place."""
    qty = StockMovement.quantity_change
    known = StockMovement.units_per_box.isnot(None)
    in_window = (StockMovement.created_at >= lo) & (StockMovement.created_at < hi)
    cols = [
        StockMovement.medicine_id.label("mid"),
        func.coalesce(func.sum(case((StockMovement.created_at < lo, qty), else_=0)), 0).label("opening"),
    ]
    for kind, types in KINDS.items():
        cols.append(func.coalesce(func.sum(case((in_window & StockMovement.movement_type.in_(types), qty), else_=0)), 0).label(kind))
    cols.append(func.coalesce(func.sum(case((in_window & StockMovement.movement_type.notin_(_KNOWN), qty), else_=0)), 0).label("other"))
    mq = db.query(*cols).filter(StockMovement.created_at < hi, known)
    if branch_id:
        mq = mq.filter(StockMovement.branch_id == branch_id)
    if medicine_id:
        mq = mq.filter(StockMovement.medicine_id == medicine_id)
    return {r.mid: r for r in mq.group_by(StockMovement.medicine_id).all()}


def _unplaceable_rows(db: Session, branch_id: Optional[int], medicine_id: Optional[int], hi: datetime) -> tuple[dict, list]:
    """The rows this report cannot place: counted per medicine and named by id, so an unclassified row is visible
    instead of silently missing from the closing."""
    uq = db.query(StockMovement.medicine_id, func.count(StockMovement.id)).filter(
        StockMovement.created_at < hi, StockMovement.units_per_box.is_(None))
    if branch_id:
        uq = uq.filter(StockMovement.branch_id == branch_id)
    if medicine_id:
        uq = uq.filter(StockMovement.medicine_id == medicine_id)
    unknown = {mid: int(n) for mid, n in uq.group_by(StockMovement.medicine_id).all()}
    unknown_ids = [i for (i,) in db.query(StockMovement.id).filter(
        StockMovement.created_at < hi, StockMovement.units_per_box.is_(None))
        .filter(*( [StockMovement.branch_id == branch_id] if branch_id else [] ))
        .filter(*( [StockMovement.medicine_id == medicine_id] if medicine_id else [] ))
        .order_by(StockMovement.id.asc()).limit(100).all()]
    return unknown, unknown_ids


def _shelf_now(db: Session, branch_id: Optional[int], medicine_id: Optional[int]) -> dict:
    """What is physically on the shelf today, in tablets, for the closing column to be checked against."""
    # the ledger counts tablets, so the shelf is whole boxes x tablets per box + loose tablets, and the pack size
    # comes from the one shared expression: a copy here would drift and show a phantom difference on every
    # medicine, because this is the shelf the difference column subtracts from
    per_box = tablets_per_box_expr()
    bq = (db.query(MedicineBatch.medicine_id,
                   func.coalesce(func.sum(MedicineBatch.quantity * per_box + func.coalesce(MedicineBatch.loose_units, 0)), 0))
          .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
          .filter((MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0)))
    if branch_id:
        bq = bq.filter(MedicineBatch.branch_id == branch_id)
    if medicine_id:
        bq = bq.filter(MedicineBatch.medicine_id == medicine_id)
    return {mid: int(n) for mid, n in bq.group_by(MedicineBatch.medicine_id).all()}


def _ledger_medicines(db: Session, ids: set, q: str) -> list:
    """The medicines the report will print: named, ordered, and narrowed by the search box."""
    # Name columns only (no ORM objects). A short id list goes in as IN (...); a long one is never bound as
    # parameters (SQLite caps them, 50k medicines would fail) and is matched in Python while one ordered scan runs.
    meds_q = db.query(Medicine.id, Medicine.name_en, Medicine.name_ar, Medicine.barcode)
    if len(ids) <= 500:
        meds_q = meds_q.filter(Medicine.id.in_(ids))
    if q.strip():
        like = f"%{escape_like(q.strip().lower())}%"
        meds_q = meds_q.filter(func.lower(Medicine.name_en).like(like, escape="\\") | func.lower(Medicine.name_ar).like(like, escape="\\") | func.lower(Medicine.barcode).like(like, escape="\\"))
    return [m for m in meds_q.order_by(Medicine.name_en.asc(), Medicine.id.asc()).all() if m.id in ids]


def _ledger_row(m, r, on_hand: dict, unknown: dict, show_shelf: bool) -> Optional[dict]:
    """One printed line, or None when the medicine has nothing to show in this period."""
    entry = {"medicine_id": m.id, "medicine_name_en": m.name_en, "medicine_name_ar": m.name_ar, "barcode": m.barcode,
             "opening": int(r.opening) if r else 0}
    for kind in list(KINDS) + ["other"]:
        entry[kind] = int(getattr(r, kind)) if r else 0
    entry["closing"] = entry["opening"] + sum(entry[k] for k in list(KINDS) + ["other"])
    if show_shelf:
        entry["on_hand_now"] = on_hand.get(m.id, 0)
        entry["difference"] = entry["on_hand_now"] - entry["closing"]
    entry["unknown_unit_rows"] = unknown.get(m.id, 0)
    if entry["opening"] or entry["closing"] or any(entry[k] for k in list(KINDS) + ["other"]) or entry.get("on_hand_now") or entry["unknown_unit_rows"]:
        return entry
    return None


def stock_ledger(db: Session, current_user: User, branch_id: Optional[int], medicine_id: Optional[int],
                 date_from: Optional[date], date_to: Optional[date], q: str, limit: int, offset: int) -> dict:
    today = clock.today()
    date_from, date_to, lo, hi = _ledger_window(date_from, date_to, today)
    branch_id = _ledger_branch(db, current_user, branch_id)

    rows = _movement_totals(db, branch_id, medicine_id, lo, hi)
    unknown, unknown_ids = _unplaceable_rows(db, branch_id, medicine_id, hi)
    show_shelf = date_to >= today
    on_hand = _shelf_now(db, branch_id, medicine_id) if show_shelf else {}

    ids = set(rows) | set(on_hand) | set(unknown)
    meds = _ledger_medicines(db, ids, q) if ids else []
    out = [e for e in (_ledger_row(m, rows.get(m.id), on_hand, unknown, show_shelf) for m in meds) if e is not None]
    return {
        # every quantity here counts tablets, the smallest sellable unit: the screen labels its columns from this
        "unit": "tablet",
        # rows whose unit is unknown: left out of every tablet number above, and reported here instead
        "unknown_unit_rows": sum(unknown.values()),
        "unknown_unit_row_ids": unknown_ids,
        "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
        "total": len(out), "rows": out[offset:offset + limit],
        "totals": {k: sum(e[k] for e in out) for k in ["opening"] + list(KINDS) + ["other", "closing"]}
                   | ({"on_hand_now": sum(e.get("on_hand_now", 0) for e in out)} if date_to >= today else {}),
    }
