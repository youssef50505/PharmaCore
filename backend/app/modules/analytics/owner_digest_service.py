"""The owner's daily/weekly digest: sales, drawer variance, low stock, expiring soon and pending approvals.

Read only, owner only. Moved out of `owner_kpi_service` unchanged; the period arithmetic it uses lives in
`owner_periods`.
"""
from datetime import datetime, time, timedelta
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core import clock
from app.models import CashOutRequest, Medicine, MedicineBatch, User
from app.shared.services import get_settings_dict, tablets_per_box_expr

from .owner_periods import _drawer_variance, _pct, _range_sales, _require_branch


def _low_stock_count(db: Session, branch_id: Optional[int], today) -> int:
    """Medicines at or below their minimum stock (same rule as the low-stock alert)."""
    # One joined query on (id, min_stock) pairs: no Medicine objects and no 50k-item IN list.
    # A medicine with sellable stock of zero (active, unexpired batches all empty) is low too: it matches the
    # low-stock alert and the dashboard card. Expired batches are not stock, so a medicine left with only expired
    # batches does not count (the digest reports those separately).
    # whole tablets on both sides, same rule as the dashboard card and serialize_medicine: the loose tablets
    # of an opened box count, and no float division can flip a boundary
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    tablets = func.sum(MedicineBatch.quantity * tpb + MedicineBatch.loose_units)
    q = (
        db.query(MedicineBatch.branch_id, MedicineBatch.medicine_id, tablets, Medicine.min_stock)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(
            Medicine.is_active == True,  # noqa: E712
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
            # no quantity filter: a medicine whose batches are all empty is low too (sum 0); loose tablets add in
        )
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    # HAVING does the comparison inside the database: no per-row Python at 200k batch rows.
    # strips_per_box/tablets_per_strip join the GROUP BY for PostgreSQL (a bare column outside an aggregate
    # is rejected there); medicine_id already determines them, so the groups do not change.
    grouped = q.group_by(
        MedicineBatch.branch_id, MedicineBatch.medicine_id, Medicine.min_stock,
        Medicine.strips_per_box, Medicine.tablets_per_strip,
    ).having(
        tablets <= Medicine.min_stock * tpb
    )
    return int(db.query(func.count()).select_from(grouped.with_entities(MedicineBatch.medicine_id).subquery()).scalar() or 0)


def _expiry_counts(db: Session, branch_id: Optional[int], today, near_days: int) -> dict:
    q = db.query(func.count(MedicineBatch.id)).filter(
        # a loose-only batch still holds stock that can expire
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), MedicineBatch.status == "active")
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    near = q.filter(MedicineBatch.expiry_date > today,
                    MedicineBatch.expiry_date <= today + timedelta(days=near_days)).scalar() or 0
    expired = q.filter(MedicineBatch.expiry_date <= today).scalar() or 0
    return {"expiring_soon": int(near), "expired": int(expired), "near_days": near_days}


def owner_digest(db: Session, period: str, branch_id: Optional[int], current_user: User) -> dict:
    """Read-only daily/weekly digest for the owner: sales, drawer variance, low stock,
    expiring soon, pending approvals. Drives the digest page/print view."""
    _require_branch(db, branch_id)
    days = 1 if period == "daily" else 7
    today0 = datetime.combine(clock.now().date(), time.min)
    start = today0 - timedelta(days=days - 1)
    end = today0 + timedelta(days=1)
    today = today0.date()
    settings = get_settings_dict(db)
    try:
        near_days = max(1, int(float(settings.get("near_expiry_days", 60))))
    except (TypeError, ValueError):
        near_days = 60

    sales = _range_sales(db, start, end, branch_id)
    prev = _range_sales(db, start - timedelta(days=days), start, branch_id)
    drawer = _drawer_variance(db, start, end, branch_id)
    cq = db.query(func.count(CashOutRequest.id), func.coalesce(func.sum(CashOutRequest.amount), 0.0)).filter(
        CashOutRequest.status == "pending")
    if branch_id:
        cq = cq.filter(CashOutRequest.branch_id == branch_id)
    pc, pa = cq.one()
    return {
        "period": period,
        "date_from": start.date().isoformat(),
        "date_to": today.isoformat(),
        "sales": sales,
        "prev_sales": prev,
        "vs_prev_pct": _pct(sales["revenue"], prev["revenue"]),
        "drawer_variance": drawer,
        "low_stock_count": _low_stock_count(db, branch_id, today),
        "expiry": _expiry_counts(db, branch_id, today, near_days),
        "pending_approvals": {"count": int(pc), "total_amount": round(float(pa), 2)},
    }
