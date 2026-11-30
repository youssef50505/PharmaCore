"""Shared accounting rules (see docs/accounting-rules.md). One place so P&L, Finance and the reports agree.

1. Revenue is net of tax. Tax collected is a liability, shown on its own line (negative when a refund returns it).
2. A refund counts on the day it was made, as a negative. The sale keeps counting on its sale day.
   Refund day = first REFUND stock movement of the sale; a refunded sale with no movement row is treated as
   refunded on its sale day (it nets to zero there).
3. Cost of goods follows the same days: a refund takes the cost back out on the refund day.
Money is Decimal; floats only appear in the API output."""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Medicine, Sale, SaleItem, SaleReturn, StockMovement
from app.shared.services import D

ZERO = Decimal("0")


def pct_change(current: Decimal, previous: Decimal) -> Optional[float]:
    """Percent change against the previous period (one decimal), or None when the previous value is zero."""
    if previous == 0:
        return None
    return float(((current - previous) / abs(previous) * Decimal("100")).quantize(Decimal("0.1")))


def _as_day(v) -> date:
    """func.date() gives a string on SQLite and a date on PostgreSQL."""
    return v if isinstance(v, date) and not isinstance(v, datetime) else date.fromisoformat(str(v)[:10])


def sale_effects(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int] = None, by_day: bool = False) -> list[dict]:
    """Rows of {branch_id, payment_method, sign, count, total, tax, cost} for the half-open window [lo, hi).
    sign +1: sales made in the window (completed or since refunded). sign -1: sales refunded in the window.
    With by_day each row also has a "day" (the sale day, or the refund day) and rows are split per day."""
    out: list[dict] = []
    day_col = func.date(Sale.created_at)
    sq = db.query(
        Sale.branch_id, Sale.payment_method, func.count(Sale.id),
        func.coalesce(func.sum(Sale.total_amount), 0.0), func.coalesce(func.sum(Sale.tax_amount), 0.0),
        func.coalesce(func.sum(Sale.total_cost), 0.0),
    ).filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    if by_day:
        sq = sq.add_columns(day_col).group_by(Sale.branch_id, Sale.payment_method, day_col)
    else:
        sq = sq.group_by(Sale.branch_id, Sale.payment_method)
    for b, pm, n, total, tax, cost, *d in sq.all():
        row = {"branch_id": b, "payment_method": pm, "sign": 1, "count": int(n), "total": D(str(total)), "tax": D(str(tax)), "cost": D(str(cost))}
        if by_day:
            row["day"] = _as_day(d[0])
        out.append(row)

    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND")
        .group_by(StockMovement.reference_id)
        .subquery()
    )
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (
        db.query(Sale.branch_id, Sale.payment_method, Sale.total_amount, Sale.tax_amount, Sale.total_cost, day.label("refund_day"))
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        # an invoice settled through returns is booked per return below (refund day = the day of each return)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    agg: dict[tuple, dict] = {}
    for b, pm, total, tax, cost, rday in rq.all():
        d_ = _as_day(rday) if by_day else None
        row = agg.setdefault((b, pm, d_), {"branch_id": b, "payment_method": pm, "sign": -1, "whole": True, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO})
        if by_day:
            row["day"] = d_
        row["count"] += 1
        row["total"] += D(str(total))
        row["tax"] += D(str(tax))
        row["cost"] += D(str(cost))
    out.extend(agg.values())
    out.extend(_return_effects(db, lo, hi, branch_id, by_day))
    return out


def _return_effects(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], by_day: bool = False) -> list[dict]:
    """One negative row per branch and payment method for the returns made in [lo, hi).
    Tax is the returned share of the sale's tax; cost is what the returned items cost."""
    q = db.query(SaleReturn).filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    if branch_id:
        q = q.filter(SaleReturn.branch_id == branch_id)
    agg: dict[tuple, dict] = {}
    returns = q.all()
    # three lookups for all the returns instead of one to three queries per return
    sale_ids = {r.sale_id for r in returns if r.sale_id}
    sales = {s.id: s for s in db.query(Sale).filter(Sale.id.in_(sale_ids)).all()} if sale_ids else {}
    items_in = {ri.sale_item_id for r in returns for ri in r.items if ri.sale_item_id}
    sale_items = {i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(items_in)).all()} if items_in else {}
    meds_in = {ri.medicine_id for r in returns for ri in r.items if not ri.sale_item_id and ri.medicine_id}
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(meds_in)).all()} if meds_in else {}
    for ret in returns:
        sale = sales.get(ret.sale_id) if ret.sale_id else None
        amount = D(str(ret.refund_amount))
        tax = ZERO
        if sale is not None and D(str(sale.total_amount)) > 0:
            tax = D(str(sale.tax_amount)) * amount / D(str(sale.total_amount))
        cost = ZERO
        for ri in ret.items:
            if ri.sale_item_id:
                it = sale_items.get(ri.sale_item_id)
                cost += D(str(it.unit_cost if it else 0)) * D(ri.quantity)
            else:
                med = meds.get(ri.medicine_id)
                per_unit = D(str(med.purchase_price or 0)) if med else ZERO
                if med and (ri.unit or "box") == "tablet":
                    per_unit = per_unit / D(max(1, (med.strips_per_box or 1) * (med.tablets_per_strip or 1)))
                cost += per_unit * D(ri.quantity)
        method = ret.refund_method or "cash"
        d_ = ret.created_at.date() if by_day else None
        row = agg.setdefault((ret.branch_id, method, d_), {"branch_id": ret.branch_id, "payment_method": method, "sign": -1, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO})
        if by_day:
            row["day"] = d_
        row["count"] += 1
        row["total"] += amount
        row["tax"] += tax
        row["cost"] += cost
    return list(agg.values())


def cashier_effects(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int] = None) -> dict[int, dict]:
    """Per cashier of the original sale: {cashier_id: {"total", "count"}} for [lo, hi), gross (tax included).
    Sales count on their sale day; a refund is taken off the cashier who made the sale, on the refund day.
    An invoice refunded in full also leaves the count; a partial return only lowers the total."""
    out: dict[int, dict] = {}

    def row(cid):
        return out.setdefault(cid, {"total": ZERO, "count": 0})

    sq = db.query(Sale.cashier_id, func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0)).filter(
        Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    for cid, n, total in sq.group_by(Sale.cashier_id).all():
        r = row(cid)
        r["count"] += int(n)
        r["total"] += D(str(total))

    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery()
    )
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (
        db.query(Sale.cashier_id, Sale.total_amount)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    for cid, total in rq.all():
        r = row(cid)
        r["count"] -= 1
        r["total"] -= D(str(total))

    retq = (
        db.query(Sale.cashier_id, func.coalesce(func.sum(SaleReturn.refund_amount), 0.0))
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    )
    if branch_id:
        retq = retq.filter(SaleReturn.branch_id == branch_id)
    for cid, amount in retq.group_by(Sale.cashier_id).all():
        row(cid)["total"] -= D(str(amount))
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
