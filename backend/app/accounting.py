"""Shared accounting rules (see docs/accounting-rules.md). One place so P&L, Finance and the reports agree.

1. Revenue is net of tax. Tax collected is a liability, shown on its own line (negative when a refund returns it).
2. A refund counts on the day it was made, as a negative. The sale keeps counting on its sale day.
   Refund day = first REFUND stock movement of the sale; a refunded sale with no movement row is treated as
   refunded on its sale day (it nets to zero there).
3. Cost of goods follows the same days: a refund takes the cost back out on the refund day.
Money is Decimal; floats only appear in the API output."""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import Sale, StockMovement
from .services import D

ZERO = Decimal("0")


def sale_effects(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int] = None) -> list[dict]:
    """Rows of {branch_id, payment_method, sign, count, total, tax, cost} for the half-open window [lo, hi).
    sign +1: sales made in the window (completed or since refunded). sign -1: sales refunded in the window."""
    out: list[dict] = []
    sq = db.query(
        Sale.branch_id, Sale.payment_method, func.count(Sale.id),
        func.coalesce(func.sum(Sale.total_amount), 0.0), func.coalesce(func.sum(Sale.tax_amount), 0.0),
        func.coalesce(func.sum(Sale.total_cost), 0.0),
    ).filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    for b, pm, n, total, tax, cost in sq.group_by(Sale.branch_id, Sale.payment_method).all():
        out.append({"branch_id": b, "payment_method": pm, "sign": 1, "count": int(n), "total": D(str(total)), "tax": D(str(tax)), "cost": D(str(cost))})

    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND")
        .group_by(StockMovement.reference_id)
        .subquery()
    )
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (
        db.query(Sale.branch_id, Sale.payment_method, Sale.total_amount, Sale.tax_amount, Sale.total_cost)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    agg: dict[tuple, dict] = {}
    for b, pm, total, tax, cost in rq.all():
        row = agg.setdefault((b, pm), {"branch_id": b, "payment_method": pm, "sign": -1, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO})
        row["count"] += 1
        row["total"] += D(str(total))
        row["tax"] += D(str(tax))
        row["cost"] += D(str(cost))
    out.extend(agg.values())
    return out


def totals(rows: list[dict]) -> dict:
    """Net-of-tax figures: revenue, tax, cogs, plus the gross sales and refunds that make them up."""
    t = {k: ZERO for k in ("sales_total", "sales_tax", "sales_cost", "refund_total", "refund_tax", "refund_cost")}
    invoices = refunded = 0
    for r in rows:
        if r["sign"] > 0:
            t["sales_total"] += r["total"]; t["sales_tax"] += r["tax"]; t["sales_cost"] += r["cost"]; invoices += r["count"]
        else:
            t["refund_total"] += r["total"]; t["refund_tax"] += r["tax"]; t["refund_cost"] += r["cost"]; refunded += r["count"]
    t["revenue"] = (t["sales_total"] - t["sales_tax"]) - (t["refund_total"] - t["refund_tax"])
    t["tax"] = t["sales_tax"] - t["refund_tax"]
    t["cogs"] = t["sales_cost"] - t["refund_cost"]
    t["invoices"] = invoices
    t["refunded_count"] = refunded
    return t
