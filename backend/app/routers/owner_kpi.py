"""Owner KPI dashboard numbers (read only, owner only). Sales are completed sales; refunded ones are not counted."""
from datetime import datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import CashOutRequest, Medicine, MedicineBatch, Sale, Shift, User
from ..services import get_settings_dict
from ..security import require_roles
from .. import clock

router = APIRouter()


def _day(db: Session, start: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id)).filter(
        Sale.status == "completed", Sale.created_at >= start, Sale.created_at < start + timedelta(days=1))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    total, n = q.one()
    total = round(float(total), 2)
    return {"revenue": total, "invoices": int(n), "avg_ticket": round(total / n, 2) if n else 0.0}


def _pct(now_v: float, base: float) -> Optional[float]:
    return round((now_v - base) / base * 100, 1) if base else None


@router.get("/api/kpi/owner")
def owner_kpi(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    today0 = datetime.combine(clock.now().date(), time.min)
    today, yest, week = (_day(db, today0 - timedelta(days=n), branch_id) for n in (0, 1, 7))

    sq = db.query(Sale.payment_method, func.coalesce(func.sum(Sale.total_amount), 0.0)).filter(
        Sale.status == "completed", Sale.created_at >= today0, Sale.created_at < today0 + timedelta(days=1))
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    split = {m or "other": round(float(t), 2) for m, t in sq.group_by(Sale.payment_method).all()}
    total_pay = sum(split.values())
    cash, card = split.get("cash", 0.0), split.get("card", 0.0)
    payment_split = {**split, "cash": cash, "card": card, "other": round(total_pay - cash - card, 2),
                     "cash_pct": round(cash / total_pay * 100, 1) if total_pay else 0.0,
                     "card_pct": round(card / total_pay * 100, 1) if total_pay else 0.0}

    tq = db.query(Sale.cashier_id, func.sum(Sale.total_amount), func.count(Sale.id)).filter(
        Sale.status == "completed", Sale.created_at >= today0, Sale.created_at < today0 + timedelta(days=1))
    if branch_id:
        tq = tq.filter(Sale.branch_id == branch_id)
    rows = tq.group_by(Sale.cashier_id).order_by(func.sum(Sale.total_amount).desc()).limit(5).all()
    names = {u.id: u for u in db.query(User).filter(User.id.in_([r[0] for r in rows] or [0])).all()}
    top_staff = [{"user_id": uid, "name_ar": names[uid].full_name_ar if uid in names else "", "name_en": names[uid].full_name_en if uid in names else "",
                  "role": names[uid].role if uid in names else "", "total": round(float(t), 2), "invoices": int(n)} for uid, t, n in rows]

    shq = db.query(Shift).filter(Shift.status == "closed", Shift.difference.isnot(None), Shift.closed_at >= today0 - timedelta(days=7))
    if branch_id:
        shq = shq.filter(Shift.branch_id == branch_id)
    diffs = [float(s.difference) for s in shq.all()]
    shift_variance = {
        "closed_shifts": len(diffs),
        "net_difference": round(sum(diffs), 2),
        "shifts_with_difference": sum(1 for d in diffs if abs(d) >= 0.01),
        "worst_difference": min(diffs, key=lambda d: -abs(d)) if diffs else 0.0,
    }
    trend = [{"date": (today0 - timedelta(days=n)).date().isoformat(), "revenue": _day(db, today0 - timedelta(days=n), branch_id)["revenue"]}
             for n in range(6, -1, -1)]
    rq = db.query(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0)).filter(
        Sale.status == "refunded", Sale.created_at >= today0, Sale.created_at < today0 + timedelta(days=1))
    wq = db.query(func.count(Sale.id)).filter(Sale.status == "refunded", Sale.created_at >= today0 - timedelta(days=6))
    if branch_id:
        rq, wq = rq.filter(Sale.branch_id == branch_id), wq.filter(Sale.branch_id == branch_id)
    rc, ra = rq.one()
    refunds = {"today_count": int(rc), "today_amount": round(float(ra), 2), "week_count": int(wq.scalar() or 0)}
    return {
        "today": today, "yesterday": yest, "last_week": week,
        "vs_yesterday_pct": _pct(today["revenue"], yest["revenue"]),
        "vs_last_week_pct": _pct(today["revenue"], week["revenue"]),
        "payment_split": payment_split, "trend": trend, "refunds": refunds, "top_staff": top_staff, "shift_variance": shift_variance,
    }


def _range_sales(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id)).filter(
        Sale.status == "completed", Sale.created_at >= start, Sale.created_at < end)
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    total, n = q.one()
    total = round(float(total), 2)
    return {"revenue": total, "invoices": int(n), "avg_ticket": round(total / n, 2) if n else 0.0}


def _drawer_variance(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(Shift).filter(
        Shift.status == "closed", Shift.difference.isnot(None), Shift.closed_at >= start, Shift.closed_at < end)
    if branch_id:
        q = q.filter(Shift.branch_id == branch_id)
    diffs = [float(s.difference) for s in q.all()]
    return {
        "closed_shifts": len(diffs),
        "net_difference": round(sum(diffs), 2),
        "shifts_with_difference": sum(1 for d in diffs if abs(d) >= 0.01),
        "worst_difference": min(diffs, key=lambda d: -abs(d)) if diffs else 0.0,
    }


def _low_stock_count(db: Session, branch_id: Optional[int], today) -> int:
    """Medicines at or below their minimum stock (same rule as the low-stock alert)."""
    # One joined query on (id, min_stock) pairs: no Medicine objects and no 50k-item IN list.
    q = (
        db.query(MedicineBatch.branch_id, MedicineBatch.medicine_id, func.sum(MedicineBatch.quantity), Medicine.min_stock)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(
            Medicine.is_active == True,  # noqa: E712
            MedicineBatch.quantity > 0,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
        )
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    avail = {}
    for bid, mid, qty, min_stock in q.group_by(MedicineBatch.branch_id, MedicineBatch.medicine_id, Medicine.min_stock).all():
        avail[(bid, mid)] = (int(qty or 0), min_stock)
    return sum(1 for qty, min_stock in avail.values() if qty <= min_stock)


def _expiry_counts(db: Session, branch_id: Optional[int], today, near_days: int) -> dict:
    q = db.query(func.count(MedicineBatch.id)).filter(
        MedicineBatch.quantity > 0, MedicineBatch.status == "active")
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    near = q.filter(MedicineBatch.expiry_date > today,
                    MedicineBatch.expiry_date <= today + timedelta(days=near_days)).scalar() or 0
    expired = q.filter(MedicineBatch.expiry_date <= today).scalar() or 0
    return {"expiring_soon": int(near), "expired": int(expired), "near_days": near_days}


@router.get("/api/kpi/owner-digest")
def owner_digest(
    period: str = Query(default="daily", pattern="^(daily|weekly)$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Read-only daily/weekly digest for the owner: sales, drawer variance, low stock,
    expiring soon, pending approvals. Drives the digest page/print view."""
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
