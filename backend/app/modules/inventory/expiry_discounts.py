"""Expiry discount suggestions: which batches will probably not sell before they expire, and a discount tier to
consider. Suggestions only: nothing here changes a price. A batch is at risk when the stock that expires no later
than it, plus the batch itself, is more than the recent sales rate can clear before its expiry date. The suggested
price never goes below the batch's purchase price."""
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.permissions import can_see_cost
from app.core.security import in_own_branch
from app.models import Medicine, MedicineBatch, User
from app.modules.inventory.stock_service import VELOCITY_DAYS, _daily_sales, batch_sell_price
from app.shared.services import D, money_float, money_round

# (days left up to, discount % when most of the batch is at risk, discount % when some of it is)
TIERS = ((30, 30, 20), (60, 20, 10), (10**6, 10, 5))


def _tier(days_left: int, at_risk_share: Decimal) -> int:
    for limit, high, low in TIERS:
        if days_left <= limit:
            return high if at_risk_share >= Decimal("0.5") else low
    return 0


def suggestions(db: Session, current_user: User, days: int, branch_id: Optional[int]) -> dict:
    if not in_own_branch(current_user, None) and current_user.branch_id is not None:
        branch_id = current_user.branch_id  # staff only see their own branch
    today = clock.today()
    cutoff = today + timedelta(days=days)
    q = (
        db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine))
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(MedicineBatch.status == "active", MedicineBatch.quantity > 0, MedicineBatch.expiry_date > today,
                Medicine.is_active == True)  # noqa: E712  (a deleted medicine is not offered a discount)
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    by_med: dict = {}
    for b in q.order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc()).all():
        by_med.setdefault(b.medicine_id, []).append(b)
    rate = _daily_sales(db, branch_id, today)
    show_cost = can_see_cost(current_user)
    rows = []
    for mid, batches in by_med.items():
        per_day = rate.get(mid, Decimal("0"))
        ahead = 0  # units that expire no later than this batch and are sold first (FEFO)
        for b in batches:
            days_left = (b.expiry_date - today).days
            clearable = per_day * D(days_left)
            overflow = D(ahead + b.quantity) - clearable
            at_risk = int(max(Decimal("0"), min(D(b.quantity), overflow)).to_integral_value(rounding="ROUND_CEILING"))
            ahead += b.quantity
            if b.expiry_date > cutoff or at_risk <= 0:
                continue
            share = D(at_risk) / D(b.quantity)
            price = D(batch_sell_price(b))
            cost = D(b.purchase_price)
            pct = _tier(days_left, share)
            if price > 0 and cost > 0:  # never suggest a price under cost
                max_pct = int(((price - cost) / price * 100).to_integral_value(rounding="ROUND_FLOOR"))
                pct = max(0, min(pct, max_pct))
            row = {
                "batch_id": b.id, "branch_id": b.branch_id, "medicine_id": mid,
                "medicine_name_en": b.medicine.name_en if b.medicine else "", "medicine_name_ar": b.medicine.name_ar if b.medicine else "",
                "batch_number": b.batch_number, "expiry_date": b.expiry_date.isoformat(), "days_left": days_left,
                "quantity": b.quantity, "avg_daily_sales": float(round(per_day, 2)), "sales_window_days": VELOCITY_DAYS,
                "units_at_risk": at_risk, "selling_price": money_float(price),
                "suggested_discount_pct": pct, "suggested_price": money_float(money_round(price * (Decimal(100) - pct) / 100)),
            }
            if show_cost:
                row["value_at_risk_cost"] = money_float(D(at_risk) * cost)
            rows.append(row)
    rows.sort(key=lambda r: (r["days_left"], -r["units_at_risk"], r["batch_id"]))
    return {"days": days, "branch_id": branch_id, "total": len(rows), "rows": rows}
