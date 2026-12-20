"""Shared figures for the analytics reports: net sales and profit from accounting rows, the category split,
and the period-against-period block. Pure computation over rows the caller already fetched, except the two
helpers that take a Session to fetch them.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Medicine
from app.modules.analytics.reports_medicine import _medicine_totals
from app.modules.analytics.reports_schemas import _Scope
from app.modules.finance.accounting import pct_change, sale_effects, totals as acct_totals
from app.shared.pack_cost import tablets_per_box
from app.shared.services import D, money_float


def margin_pct(profit, revenue) -> float:
    """Profit as a share of the revenue it was made on - both sides net of VAT.

    One definition, one base: a margin cannot move because the shop's tax rate moved, and every screen that prints
    one prints this one (#2196). It was computed three ways - net profit over gross sales in the branch comparison
    and the daily export (43.9% where the P&L said 50.0%), net over net in the P&L - so the same day carried two
    margins. `share_pct` is not this: a share of sales is not a margin.
    """
    revenue = D(revenue)
    if not revenue:
        return 0.0
    return float((D(profit) / revenue * D(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def net_figures(rows: list[dict]) -> dict:
    """Sales (gross, with tax), profit and invoice count from accounting rows. A refund counts negative on the day
    it was made; the sale keeps counting on its sale day (docs/accounting-rules.md)."""
    t = acct_totals(rows)
    # invoices: sales made, minus invoices refunded in full (a partial return does not cancel the invoice)
    cancelled = sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    # `revenue` is the base every margin is taken on (net of VAT); `sales` is what the customer paid, tax included
    revenue, cogs = t.get("revenue", Decimal("0")), t.get("cogs", Decimal("0"))
    return {"sales": t.get("sales_total", Decimal("0")) - t.get("refund_total", Decimal("0")), "revenue": revenue,
            "profit": revenue - cogs, "count": t.get("invoices", 0) - cancelled}

def sales_totals(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    return net_figures(sale_effects(db, start, end, branch_id))

def category_breakdown(db: Session, scope: _Scope, totals: dict = None) -> list[dict]:
    """Revenue, units (tablets when the medicine splits) and profit per category, net of refunds.

    `totals` is the map the caller may already have built with `_medicine_totals` (the analytics page needs the same
    rows for its leaders): the query behind it scans every sale line, so it is not run twice for one page."""
    if totals is None:
        totals = _medicine_totals(db, scope)
    cat: dict = {}
    ids = sorted(i for i in totals if i is not None)
    for i in range(0, len(ids), 500):  # only medicines sold in the window
        for m in db.query(Medicine.id, Medicine.category, Medicine.strips_per_box, Medicine.tablets_per_strip).filter(Medicine.id.in_(ids[i:i + 500])):
            cat[m.id] = (m.category, tablets_per_box(m))
    out: dict = {}
    for mid, t in totals.items():
        if mid not in cat:
            continue
        category, per_box = cat[mid]
        r = out.setdefault(category, {"revenue": Decimal("0"), "units": 0, "profit": Decimal("0")})
        r["revenue"] += t["revenue"]
        r["profit"] += t["profit"]
        r["units"] += t["box_qty"] * per_box + t["loose_qty"]
    rows = [{"category": c, "revenue": money_float(v["revenue"]), "units": int(v["units"]), "profit": money_float(v["profit"])}
            for c, v in out.items()]
    return sorted(rows, key=lambda r: r["revenue"], reverse=True)

def period_comparison(db: Session, scope: _Scope, count: int, d_start: date, d_end: date, total_sales: Decimal, total_profit: Decimal) -> dict:
    """The period block, the previous period of the same length, the change in percent and the daily series."""
    days = (d_end - d_start).days + 1
    prev = sales_totals(db, scope.start - timedelta(days=days), scope.start, scope.branch_id)
    daily: dict[date, dict] = {d_start + timedelta(days=i): {"sales": Decimal("0"), "profit": Decimal("0"), "invoices": 0} for i in range(days)}
    day_rows: dict[date, list] = {}
    for r in sale_effects(db, scope.start, scope.end, scope.branch_id, by_day=True):
        day_rows.setdefault(r["day"], []).append(r)
    for d, rows_ in day_rows.items():
        row = daily.get(d)
        if row is not None:
            f = net_figures(rows_)
            row["sales"], row["profit"], row["invoices"] = f["sales"], f["profit"], f["count"]
    prev_avg = prev["sales"] / D(prev["count"]) if prev["count"] else Decimal("0")
    cur_avg = total_sales / D(count) if count else Decimal("0")
    return {
        "period": {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days},
        "previous_period": {
            "date_from": (d_start - timedelta(days=days)).isoformat(),
            "date_to": (d_start - timedelta(days=1)).isoformat(),
            "total_sales": money_float(prev["sales"]),
            "total_profit": money_float(prev["profit"]),
            "total_transactions": prev["count"],
            "avg_ticket": money_float(prev_avg),
        },
        "change_pct": {
            "total_sales": pct_change(total_sales, prev["sales"]),
            "total_profit": pct_change(total_profit, prev["profit"]),
            "total_transactions": pct_change(D(count), D(prev["count"])),
            "avg_ticket": pct_change(cur_avg, prev_avg),
        },
        "daily": [
            {"date": d.isoformat(), "sales": money_float(v["sales"]), "profit": money_float(v["profit"]), "invoices": v["invoices"]}
            for d, v in daily.items()
        ],
    }

def without_profit(result: dict) -> None:
    """Profit is for the owner only. Sales and quantities stay visible."""
    def strip(rows):
        return [{k: v for k, v in r.items() if k != "profit"} for r in rows]

    result["summary"].pop("total_profit", None)
    result["highest_profit"] = []
    for key in ("most_sold", "least_sold", "category_breakdown"):
        result[key] = strip(result[key])
    if "period" in result:
        result["previous_period"].pop("total_profit", None)
        result["change_pct"].pop("total_profit", None)
        result["daily"] = strip(result["daily"])
