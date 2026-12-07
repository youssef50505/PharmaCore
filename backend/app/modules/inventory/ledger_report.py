"""Stock ledger report: for each medicine, opening quantity, what came in and went out in the period by kind, and the
closing quantity, all from the stock movement history. When the period ends today it also shows the quantity on the
shelves now and the difference, so a movement that was never recorded (old data, direct database edits) is visible
instead of hidden. Tablets (the smallest sellable unit) only, no cost figures."""
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy import case, func, or_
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


def stock_ledger(db: Session, current_user: User, branch_id: Optional[int], medicine_id: Optional[int],
                 date_from: Optional[date], date_to: Optional[date], q: str, limit: int, offset: int) -> dict:
    today = clock.today()
    date_to = date_to or today
    date_from = date_from or date_to.replace(day=1)
    if date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")  # same cap as the finance ledger
    lo = datetime.combine(date_from, time.min)
    hi = datetime.combine(date_to + timedelta(days=1), time.min)
    if not in_own_branch(current_user, None) and current_user.branch_id is not None:
        branch_id = current_user.branch_id  # staff only see their own branch
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")

    qty = StockMovement.quantity_change
    # A row the base-unit migration could not classify keeps its stored number and keeps units_per_box NULL, so its
    # unit is unknown. It is left out of the tablet columns rather than converted with today's pack (what #1204
    # refused to guess), and it is counted instead so the owner sees how many rows the ledger cannot place.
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
    rows = {r.mid: r for r in mq.group_by(StockMovement.medicine_id).all()}

    # the rows this report cannot place: counted per medicine and named by id, so an unclassified row is visible
    # instead of silently missing from the closing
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

    on_hand: dict = {}
    expired_units: dict = {}
    expired_value: dict = {}
    if date_to >= today:
        # the ledger counts tablets, so the shelf is whole boxes x tablets per box + loose tablets, and the pack size
        # comes from the one shared expression: a copy here would drift and show a phantom difference on every
        # medicine, because this is the shelf the difference column subtracts from.
        # The shelf is read in two buckets, because the two questions are different: what is physically on it (the
        # figure the closing column reconciles against, so the difference keeps measuring the data), and what can never
        # be sold. The expired bucket is reported beside the shelf count, with its own value - a unit written off as
        # unsellable keeps its row and its quantity but is worth zero here, because its cost has already left
        # inventory for expenses (#1701).
        per_box = tablets_per_box_expr()
        shelf_units = func.coalesce(
            func.sum(MedicineBatch.quantity * per_box + func.coalesce(MedicineBatch.loose_units, 0)), 0)
        price = func.coalesce(MedicineBatch.purchase_price, 0)
        shelf_value = func.coalesce(func.sum(
            MedicineBatch.quantity * price
            + func.coalesce(MedicineBatch.loose_units, 0) * price / func.nullif(per_box, 0)), 0)
        dead = or_(MedicineBatch.status.in_(("disposed", "returned", "expired")), MedicineBatch.expiry_date <= today)

        def _bucket(expr, cond=None):
            bq = (db.query(MedicineBatch.medicine_id, expr)
                  .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                  .filter((MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0)))
            if cond is not None:
                bq = bq.filter(cond)
            if branch_id:
                bq = bq.filter(MedicineBatch.branch_id == branch_id)
            if medicine_id:
                bq = bq.filter(MedicineBatch.medicine_id == medicine_id)
            return {mid: n for mid, n in bq.group_by(MedicineBatch.medicine_id).all()}

        on_hand = {mid: int(n) for mid, n in _bucket(shelf_units).items()}
        expired_units = {mid: int(n) for mid, n in _bucket(shelf_units, dead).items()}
        expired_value = {mid: float(n or 0) for mid, n in _bucket(shelf_value, dead).items()}
        # what has already been written off as unsellable: subtracted from the expired value so a written-off unit is
        # worth zero here, the same as on the expiry screen, instead of being counted as stock after it was expensed
        written_off = dict(
            db.query(StockMovement.medicine_id, func.coalesce(func.sum(StockMovement.written_off_value), 0))
            .filter(StockMovement.written_off_value.isnot(None), StockMovement.written_off_value != 0)
            .group_by(StockMovement.medicine_id).all()
        )
        expired_value = {mid: max(0.0, v - float(written_off.get(mid, 0) or 0)) for mid, v in expired_value.items()}

    ids = set(rows) | set(on_hand) | set(unknown)
    meds = []
    if ids:
        # Name columns only (no ORM objects). A short id list goes in as IN (...); a long one is never bound as
        # parameters (SQLite caps them, 50k medicines would fail) and is matched in Python while one ordered scan runs.
        meds_q = db.query(Medicine.id, Medicine.name_en, Medicine.name_ar, Medicine.barcode)
        if len(ids) <= 500:
            meds_q = meds_q.filter(Medicine.id.in_(ids))
        if q.strip():
            like = f"%{escape_like(q.strip().lower())}%"
            meds_q = meds_q.filter(func.lower(Medicine.name_en).like(like, escape="\\") | func.lower(Medicine.name_ar).like(like, escape="\\") | func.lower(Medicine.barcode).like(like, escape="\\"))
        meds = [m for m in meds_q.order_by(Medicine.name_en.asc(), Medicine.id.asc()).all() if m.id in ids]

    out = []
    for m in meds:
        r = rows.get(m.id)
        entry = {"medicine_id": m.id, "medicine_name_en": m.name_en, "medicine_name_ar": m.name_ar, "barcode": m.barcode,
                 "opening": int(r.opening) if r else 0}
        for kind in list(KINDS) + ["other"]:
            entry[kind] = int(getattr(r, kind)) if r else 0
        entry["closing"] = entry["opening"] + sum(entry[k] for k in list(KINDS) + ["other"])
        if date_to >= today:
            entry["on_hand_now"] = on_hand.get(m.id, 0)
            entry["difference"] = entry["on_hand_now"] - entry["closing"]
            # still in the shop, never sellable: shown with its value instead of inflating the sellable count
            entry["expired_now"] = expired_units.get(m.id, 0)
            entry["expired_value"] = round(expired_value.get(m.id, 0.0), 2)
        entry["unknown_unit_rows"] = unknown.get(m.id, 0)
        if (entry["opening"] or entry["closing"] or any(entry[k] for k in list(KINDS) + ["other"])
                or entry.get("on_hand_now") or entry.get("expired_now") or entry["unknown_unit_rows"]):
            out.append(entry)
    return {
        # every quantity here counts tablets, the smallest sellable unit: the screen labels its columns from this
        "unit": "tablet",
        # rows whose unit is unknown: left out of every tablet number above, and reported here instead
        "unknown_unit_rows": sum(unknown.values()),
        "unknown_unit_row_ids": unknown_ids,
        "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
        "total": len(out), "rows": out[offset:offset + limit],
        "totals": {k: sum(e[k] for e in out) for k in ["opening"] + list(KINDS) + ["other", "closing"]}
                   | ({"on_hand_now": sum(e.get("on_hand_now", 0) for e in out),
                       "expired_now": sum(e.get("expired_now", 0) for e in out),
                       "expired_value": round(sum(e.get("expired_value", 0.0) for e in out), 2)}
                      if date_to >= today else {}),
    }
