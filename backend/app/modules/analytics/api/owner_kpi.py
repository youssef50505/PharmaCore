"""Owner KPI dashboard numbers (read only, owner only). Refunds count negative on the day they were made."""
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.models import Branch, CashOutRequest, Medicine, MedicineBatch, Sale, Shift, StockMovement, User
from app.shared.services import get_settings_dict
from app.core.security import require_roles
from app.core import clock
from app.modules.finance.accounting import cashier_effects, sale_effects, totals

router = APIRouter()


def _range_sales(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    rows = sale_effects(db, start, end, branch_id)
    t = totals(rows)
    gross = float((t["sales_total"] - t["refund_total"]).quantize(Decimal("0.01")))
    n = t["invoices"] - sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    return {"revenue": gross, "invoices": n, "avg_ticket": round(gross / n, 2) if n else 0.0}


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


def _day_sales(db: Session, start: datetime, branch_id: Optional[int]) -> dict:
    return _range_sales(db, start, start + timedelta(days=1), branch_id)


def _require_branch(db: Session, branch_id: Optional[int]) -> None:
    """An unknown branch is an error, not an all-zero branch (same answer as /api/dashboard/summary)."""
    if branch_id is not None and (not 0 < branch_id < 2 ** 31 or db.get(Branch, branch_id) is None):  # past the integer column is a 500 on Postgres
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")


def _pct(now_v: float, base: float) -> Optional[float]:
    return round((now_v - base) / base * 100, 1) if base else None


@router.get("/api/kpi/owner")
def owner_kpi(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    _require_branch(db, branch_id)
    today0 = datetime.combine(clock.now().date(), time.min)
    today, yest, week = (_day_sales(db, today0 - timedelta(days=n), branch_id) for n in (0, 1, 7))

    split_d: dict[str, Decimal] = {}
    for r in sale_effects(db, today0, today0 + timedelta(days=1), branch_id):
        key = r["payment_method"] or "other"
        split_d[key] = split_d.get(key, Decimal("0")) + (r["total"] if r["sign"] > 0 else -r["total"])
    split = {m: round(float(t), 2) for m, t in split_d.items()}
    total_pay = sum(split.values())
    cash, card = split.get("cash", 0.0), split.get("card", 0.0)
    payment_split = {**split, "cash": cash, "card": card, "other": round(total_pay - cash - card, 2),
                     "cash_pct": round(cash / total_pay * 100, 1) if total_pay else 0.0,
                     "card_pct": round(card / total_pay * 100, 1) if total_pay else 0.0}

    eff = cashier_effects(db, today0, today0 + timedelta(days=1), branch_id)
    rows = sorted(((cid, v["total"], v["count"]) for cid, v in eff.items()), key=lambda r: r[1], reverse=True)[:5]
    names = {u.id: u for u in db.query(User).filter(User.id.in_([r[0] for r in rows] or [0])).all()}
    top_staff = [{"user_id": uid, "name_ar": names[uid].full_name_ar if uid in names else "", "name_en": names[uid].full_name_en if uid in names else "",
                  "role": names[uid].role if uid in names else "", "total": round(float(t), 2), "invoices": max(0, int(n))} for uid, t, n in rows]

    shift_variance = _drawer_variance(db, today0 - timedelta(days=7), today0 + timedelta(days=1), branch_id)
    trend = [{"date": (today0 - timedelta(days=n)).date().isoformat(), "revenue": _day_sales(db, today0 - timedelta(days=n), branch_id)["revenue"]}
             for n in range(6, -1, -1)]
    # Refunds count on the day they were made (accounting rule): a fully refunded invoice's refund day is its
    # first REFUND stock movement, falling back to the sale day when no movement was recorded (same day rule as
    # accounting.sale_effects). Keying the card on the sale day hid yesterday's invoices refunded today.
    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery()
    )
    rday = func.coalesce(first_refund.c.at, Sale.created_at)

    def refunded_between(lo: datetime, hi: datetime):
        q = (db.query(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
             .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
             .filter(Sale.status == "refunded", rday >= lo, rday < hi))
        if branch_id:
            q = q.filter(Sale.branch_id == branch_id)
        return q.one()

    rc, ra = refunded_between(today0, today0 + timedelta(days=1))
    wc = refunded_between(today0 - timedelta(days=6), today0 + timedelta(days=1))[0]
    refunds = {"today_count": int(rc), "today_amount": round(float(ra), 2), "week_count": int(wc or 0)}
    return {
        "today": today, "yesterday": yest, "last_week": week,
        "vs_yesterday_pct": _pct(today["revenue"], yest["revenue"]),
        "vs_last_week_pct": _pct(today["revenue"], week["revenue"]),
        "payment_split": payment_split, "trend": trend, "refunds": refunds, "top_staff": top_staff, "shift_variance": shift_variance,
    }


def _low_stock_count(db: Session, branch_id: Optional[int], today) -> int:
    """Medicines at or below their minimum stock (same rule as the low-stock alert)."""
    # One joined query on (id, min_stock) pairs: no Medicine objects and no 50k-item IN list.
    # A medicine with sellable stock of zero (active, unexpired batches all empty) is low too: it matches the
    # low-stock alert and the dashboard card. Expired batches are not stock, so a medicine left with only expired
    # batches does not count (the digest reports those separately).
    # whole tablets on both sides, same rule as the dashboard card and serialize_medicine: the loose tablets
    # of an opened box count, and no float division can flip a boundary
    tpb = case((Medicine.strips_per_box > 1, Medicine.strips_per_box), else_=1) * case(
        (Medicine.tablets_per_strip > 1, Medicine.tablets_per_strip), else_=1)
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


@router.get("/api/kpi/owner-digest")
def owner_digest(
    period: str = Query(default="daily", pattern="^(daily|weekly)$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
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
