"""The branch comparison report: this period against the one before it, branch by branch, with profit only
for the roles allowed to see it.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core.permissions import can_see_profit
from app.models import Branch, User
from app.modules.analytics.report_export import pct_of, report_period
from app.modules.analytics.reports_figures import margin_pct, net_figures
from app.modules.finance.accounting import pct_change, sale_effects
from app.shared.services import D, money_float


def _branch_net_figures(db: Session, lo: datetime, hi: datetime) -> dict:
    """Sales, profit and invoice count per branch for one window."""
    by_branch: dict[int, list] = {}
    for r in sale_effects(db, lo, hi):
        by_branch.setdefault(r["branch_id"], []).append(r)
    return {b: net_figures(rows_) for b, rows_ in by_branch.items()}

def _branch_comparison_row(branch, cur: dict, prev: dict, show_profit: bool) -> dict:
    """One branch's row: this period against the one before it, with profit only for those who may see it."""
    row = {
        "branch_id": branch.id,
        "name_en": branch.name_en,
        "name_ar": branch.name_ar,
        "total_sales": money_float(cur["sales"]),
        "invoices": cur["count"],
        "avg_ticket": money_float(cur["sales"] / D(cur["count"])) if cur["count"] else 0.0,
        "previous_sales": money_float(prev["sales"]),
        "sales_change_pct": pct_change(cur["sales"], prev["sales"]),
    }
    if show_profit:
        row["total_profit"] = money_float(cur["profit"])
        row["margin_pct"] = margin_pct(cur["profit"], cur["revenue"])
        row["profit_change_pct"] = pct_change(cur["profit"], prev["profit"])
    return row

def branch_comparison(date_from: Optional[date], date_to: Optional[date], db: Session, current_user: User):
    d_start, d_end = report_period(30, date_from, date_to)
    days = (d_end - d_start).days + 1
    start = datetime.combine(d_start, datetime.min.time())
    end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    prev_start = start - timedelta(days=days)

    cur, prev = _branch_net_figures(db, start, end), _branch_net_figures(db, prev_start, start)
    show_profit = can_see_profit(current_user)
    rows = []
    for b in db.query(Branch).filter(~Branch.code.like("~deleted~%")).order_by(Branch.id).all():
        blank = {"sales": Decimal("0"), "revenue": Decimal("0"), "profit": Decimal("0"), "count": 0}
        c = cur.get(b.id, blank)
        p = prev.get(b.id, blank)
        rows.append(_branch_comparison_row(b, c, p, show_profit))
    total_sales = sum((D(r["total_sales"]) for r in rows), Decimal("0"))
    for r in rows:
        r["share_pct"] = float(pct_of(D(r["total_sales"]), total_sales))
    rows.sort(key=lambda r: r["total_sales"], reverse=True)
    return {
        "period": {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days},
        "branches": rows,
        "totals": {
            "total_sales": money_float(total_sales),
            "invoices": sum(r["invoices"] for r in rows),
            **({"total_profit": money_float(sum((D(r["total_profit"]) for r in rows), Decimal("0")))} if show_profit else {}),
        },
    }
