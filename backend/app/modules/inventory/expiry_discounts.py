"""Expiry discount suggestions: which batches will probably not sell before they expire, and a discount tier to
consider. Suggestions only: nothing here changes a price. A batch is at risk when the stock that expires no later
than it, plus the batch itself, is more than the recent sales rate can clear before its expiry date. The suggested
price never goes below the batch's purchase price."""
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.permissions import can_see_cost
from app.core.security import in_own_branch
from app.models import Medicine, MedicineBatch, User
from app.modules.inventory.stock_service import VELOCITY_DAYS, _daily_sales
from app.shared.pack_cost import tablets_per_box_of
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
    # Rows past the window never emit a suggestion, and because the walk is expiry-ascending they never
    # change `ahead` for an in-window batch either - so the cutoff belongs in SQL. On a big inventory the
    # unbounded scan loaded every live batch as an ORM object (~45k objects at 50k batches, ~1 s) per call.
    flt = [
        # an opened box holds no whole boxes but still holds tablets, and those tablets expire with the batch
        MedicineBatch.status == "active",
        (MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0),
        MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= cutoff,
        Medicine.is_active == True,  # noqa: E712  (a deleted medicine is not offered a discount)
    ]
    if branch_id:
        flt.append(MedicineBatch.branch_id == branch_id)
    # only the columns the suggestion rows need, not whole ORM batches + medicines
    q = (
        db.query(
            MedicineBatch.id, MedicineBatch.branch_id, MedicineBatch.medicine_id, MedicineBatch.batch_number,
            MedicineBatch.expiry_date, MedicineBatch.quantity, MedicineBatch.loose_units, MedicineBatch.purchase_price,
            MedicineBatch.selling_price, Medicine.name_en, Medicine.name_ar, Medicine.selling_price,
            Medicine.strips_per_box, Medicine.tablets_per_strip,
        )
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(*flt)
    )
    by_med: dict = {}
    for tup in q.order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc()).all():
        by_med.setdefault(tup[2], []).append(tup)
    rate = _daily_sales(db, branch_id, today)
    show_cost = can_see_cost(current_user)
    rows = []
    for mid, batches in by_med.items():
        per_day = rate.get(mid, Decimal("0"))
        ahead = 0  # units that expire no later than this batch and are sold first (FEFO)
        for (bid, br, _mid, bno, expiry, qty, loose, purchase, batch_sell, med_en, med_ar, med_sell, spb, tps) in batches:
            days_left = (expiry - today).days
            # the batch's stock in boxes equivalent: whole boxes plus the opened box's tablets as their share of one
            pack = tablets_per_box_of(spb, tps)
            stock = D(qty) + D(loose or 0) / D(pack)
            clearable = per_day * D(days_left)
            overflow = D(ahead + stock) - clearable
            at_risk = max(Decimal("0"), min(stock, overflow))
            ahead += stock
            if at_risk <= 0:
                continue
            share = at_risk / stock
            # the batch's own selling price, falling back to the medicine's default (batch_sell_price)
            price = D(batch_sell if batch_sell is not None else (med_sell or 0))
            cost = D(purchase)
            pct = _tier(days_left, share)
            if price > 0 and cost > 0:  # never suggest a price under cost
                max_pct = int(((price - cost) / price * 100).to_integral_value(rounding="ROUND_FLOOR"))
                pct = max(0, min(pct, max_pct))
            row = {
                "batch_id": bid, "branch_id": br, "medicine_id": mid,
                "medicine_name_en": med_en or "", "medicine_name_ar": med_ar or "",
                "batch_number": bno, "expiry_date": expiry.isoformat(), "days_left": days_left,
                "quantity": qty, "unit": "box", "loose_units": loose or 0, "loose_unit": "tablet",
                "avg_daily_sales": float(round(per_day, 2)), "sales_window_days": VELOCITY_DAYS,
                # whole boxes plus the fraction of an opened box, so a batch with only loose tablets is at risk too
                "units_at_risk": float(round(at_risk, 3)), "units_at_risk_unit": "box_equivalent",
                "selling_price": money_float(price),
                "suggested_discount_pct": pct, "suggested_price": money_float(money_round(price * (Decimal(100) - pct) / 100)),
            }
            if show_cost:
                row["value_at_risk_cost"] = money_float(D(at_risk) * cost)
            rows.append(row)
    rows.sort(key=lambda r: (r["days_left"], -r["units_at_risk"], r["batch_id"]))
    return {"days": days, "branch_id": branch_id, "total": len(rows), "rows": rows}
