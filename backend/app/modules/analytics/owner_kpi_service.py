"""Owner KPI dashboard numbers (read only, owner only). Refunds count negative on the day they were made."""
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.shared.refund_days import first_refund_subquery, refund_day, undated_refunds
from app.core import clock
from app.models import Sale, StockMovement, User
from app.modules.finance.accounting import cashier_effects, sale_effects

# Re-exported: the dashboard and the digest are one owner surface, and callers, tests and the router import them from
# here (`tests/test_pack_size_expr_one_place.py` imports `_low_stock_count`). The code lives in the two modules below.
from .owner_digest_service import _expiry_counts, _low_stock_count, owner_digest  # noqa: F401
from .owner_periods import (  # noqa: F401
    _day_sales,
    _drawer_variance,
    _pct,
    _range_sales,
    _require_branch,
)


def owner_kpi(db: Session, branch_id: Optional[int], current_user: User) -> dict:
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
    rday = refund_day(first_refund)

    def refunded_between(lo: datetime, hi: datetime):
        q = (db.query(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
             .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
             .filter(Sale.status == "refunded", rday >= lo, rday < hi))
        if branch_id:
            q = q.filter(Sale.branch_id == branch_id)
        return q.one()

    rc, ra = refunded_between(today0, today0 + timedelta(days=1))
    wc = refunded_between(today0 - timedelta(days=6), today0 + timedelta(days=1))[0]
    refunds = {"today_count": int(rc), "today_amount": round(float(ra), 2), "week_count": int(wc or 0),
               "undated_count": undated_refunds(db, branch_id)}
    return {
        "today": today, "yesterday": yest, "last_week": week,
        "vs_yesterday_pct": _pct(today["revenue"], yest["revenue"]),
        "vs_last_week_pct": _pct(today["revenue"], week["revenue"]),
        "payment_split": payment_split, "trend": trend, "refunds": refunds, "top_staff": top_staff, "shift_variance": shift_variance,
    }
