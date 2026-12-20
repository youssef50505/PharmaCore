"""Shared accounting rules (see docs/accounting-rules.md). One place so P&L, Finance and the reports agree.

1. Revenue is net of tax. Tax collected is a liability, shown on its own line (negative when a refund returns it).
2. A refund counts on the day it was made, as a negative. The sale keeps counting on its sale day.
   Refund day = first REFUND stock movement of the sale; a refunded sale with no movement row is treated as
   refunded on its sale day (it nets to zero there).
3. Cost of goods follows the same days: a refund takes the cost back out on the refund day.
Money is Decimal; floats only appear in the API output."""
from datetime import date, datetime
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session, selectinload

from decimal import Decimal
from app.models import DeliveryRemittance, Medicine, Sale, SaleClaim, SaleItem, SaleReturn
from app.shared.refund_days import first_refund_subquery, not_settled_by_returns, refund_day
from app.shared.services import D, money_round, unit_cost_share
from app.shared.values import paid_by_line, refund_tax, refund_tax_share_amount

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
    """Rows of {branch_id, payment_method, sign, count, total, tax, cost, debt, insured} for the half-open window [lo, hi).
    debt is the part of a credit sale (or of its refund) that is customer debt, not money paid: 0 for every other method.
    insured is the insurer's or company's share of the sales (or of the returns): owed by the company, not money received.
    sign +1: sales made in the window (completed or since refunded). sign -1: sales refunded in the window.
    With by_day each row also has a "day" (the sale day, or the refund day) and rows are split per day."""
    out: list[dict] = []
    day_col = func.date(Sale.created_at)
    sq = db.query(
        Sale.branch_id, Sale.payment_method, func.count(Sale.id),
        func.coalesce(func.sum(Sale.total_amount), 0.0), func.coalesce(func.sum(Sale.tax_amount), 0.0),
        func.coalesce(func.sum(Sale.total_cost), 0.0),
        func.coalesce(func.sum(case((func.coalesce(Sale.amount_paid, 0) < Sale.total_amount, func.coalesce(Sale.amount_paid, 0)),
                                    else_=Sale.total_amount)), 0.0),
        func.coalesce(func.sum(SaleClaim.company_share), 0.0),
        # pay-at-the-door cash: with the driver until he remits it (not drawer cash), and what the customer did not hand over
        func.coalesce(func.sum(case((Sale.cash_at_door.is_(True), Sale.total_amount), else_=0.0)), 0.0),
        func.coalesce(func.sum(case(((Sale.cash_at_door.is_(True)) & (Sale.delivery_status == "delivered")
                                     & (func.coalesce(Sale.delivery_collected, 0) < Sale.total_amount),
                                     Sale.total_amount - func.coalesce(Sale.delivery_collected, 0)), else_=0.0)), 0.0),
    ).outerjoin(SaleClaim, SaleClaim.sale_id == Sale.id).filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    if by_day:
        sq = sq.add_columns(day_col).group_by(Sale.branch_id, Sale.payment_method, day_col)
    else:
        sq = sq.group_by(Sale.branch_id, Sale.payment_method)
    for b, pm, n, total, tax, cost, paid, insured, door, door_short, *d in sq.all():
        debt = D(str(total)) - D(str(paid)) if pm == "credit" else ZERO
        row = {"branch_id": b, "payment_method": pm, "sign": 1, "count": int(n), "total": D(str(total)), "tax": D(str(tax)),
               "cost": D(str(cost)), "debt": debt, "insured": D(str(insured)),
               "door": D(str(door)) if pm == "cash" else ZERO, "door_short": D(str(door_short)) if pm == "cash" else ZERO}
        if by_day:
            row["day"] = _as_day(d[0])
        out.append(row)

    first_refund = first_refund_subquery(db)
    day = refund_day(first_refund)
    rq = (
        db.query(Sale.branch_id, Sale.payment_method, Sale.total_amount, Sale.tax_amount, Sale.total_cost, day.label("refund_day"), Sale.amount_paid,
                 Sale.id, Sale.cash_at_door, Sale.delivery_status, Sale.delivery_collected, Sale.refund_debt_cancelled)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        # an invoice settled through returns is booked per return below (refund day = the day of each return)
        .filter(not_settled_by_returns(db))
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    agg: dict[tuple, dict] = {}
    refunded = rq.all()
    door_ids = [r[7] for r in refunded if r[8] and r[2] is not None and r[1] == "cash"]
    remitted: dict[int, Decimal] = {}
    if door_ids:  # what the driver already handed over is in cash, the rest of a door invoice is still with him (1050)
        for sid, amt in db.query(DeliveryRemittance.sale_id, func.sum(DeliveryRemittance.amount)).filter(DeliveryRemittance.sale_id.in_(door_ids)).group_by(DeliveryRemittance.sale_id).all():
            remitted[sid] = D(str(amt or 0))
    for b, pm, total, tax, cost, rday, paid, sid, at_door, dstatus, dcollected, rdc in refunded:
        d_ = _as_day(rday) if by_day else None
        row = agg.setdefault((b, pm, d_), {"branch_id": b, "payment_method": pm, "sign": -1, "whole": True, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO, "debt": ZERO, "insured": ZERO})
        if at_door and pm == "cash":
            short = max(ZERO, D(str(total)) - D(str(dcollected or 0))) if dstatus == "delivered" else ZERO
            row["door_out"] = row.get("door_out", ZERO) + max(ZERO, D(str(total)) - short - remitted.get(sid, ZERO))
        if rdc is not None:  # stored split (paid-then-refunded): only the still-unpaid remainder cancelled debt
            row["debt"] += D(str(rdc))
        elif pm == "credit":  # the unpaid debt is cancelled, what the customer paid up front goes back
            row["debt"] += D(str(total)) - min(D(str(paid or 0)), D(str(total)))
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
    # the return lines, and the sale lines they came off, are read with the returns: touching them one return at a
    # time was one lazy SELECT per return (1,143 of them in one month's dashboard) for rows a join already has
    q = (db.query(SaleReturn).options(selectinload(SaleReturn.items))
         .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        q = q.filter(SaleReturn.branch_id == branch_id)
    agg: dict[tuple, dict] = {}
    returns = q.all()
    # three lookups for all the returns instead of one to three queries per return
    sale_ids = {r.sale_id for r in returns if r.sale_id}
    sales = ({s.id: s for s in db.query(Sale).options(selectinload(Sale.items))
              .filter(Sale.id.in_(sale_ids)).all()} if sale_ids else {})
    items_in = {ri.sale_item_id for r in returns for ri in r.items if ri.sale_item_id}
    sale_items = {i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(items_in)).all()} if items_in else {}
    # every returned medicine, tied to an invoice line or not: a strip off a box line is priced against its box
    meds_in = {ri.medicine_id for r in returns for ri in r.items if ri.medicine_id}
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(meds_in)).all()} if meds_in else {}
    from app.modules.pos.shift_read_model import credit_debt_part, return_rails  # local import: pos imports finance

    prior_by_sale: dict[int, Decimal] = {}  # refunds of the same sale made before each return, in id order
    credit_sale_ids = {r.sale_id for r in returns if r.sale_id and r.refund_method == "credit" and r.debt_part is None}
    refunds_by_sale: dict[int, list] = {}
    if credit_sale_ids:  # one read for every prior refund, instead of a SELECT per credit return
        for r in db.query(SaleReturn).filter(SaleReturn.sale_id.in_(credit_sale_ids)).all():
            refunds_by_sale.setdefault(r.sale_id, []).append(r)
    # pay-at-the-door invoices: the part the driver still holds (1050) is given back out of that account, not out of cash
    door_sales = [s.id for s in sales.values() if getattr(s, "cash_at_door", False) and s.payment_method == "cash"]
    door_remitted: dict[int, Decimal] = {}
    if door_sales:
        for sid, amt in db.query(DeliveryRemittance.sale_id, func.sum(DeliveryRemittance.amount)).filter(DeliveryRemittance.sale_id.in_(door_sales)).group_by(DeliveryRemittance.sale_id).all():
            door_remitted[sid] = D(str(amt or 0))
    door_released: dict[int, Decimal] = {}
    for ret in sorted(returns, key=lambda r: r.id):
        sale = sales.get(ret.sale_id) if ret.sale_id else None
        amount = D(str(ret.refund_amount))
        debt = ZERO
        if ret.debt_part is not None:  # stored split (paid-then-returned): exact, and later payments cannot move it
            debt = D(str(ret.debt_part))
        elif sale is not None and ret.refund_method == "credit":
            if ret.sale_id not in prior_by_sale:
                prior_by_sale[ret.sale_id] = sum((D(str(r.refund_amount)) for r in refunds_by_sale.get(ret.sale_id, [])
                                                  if r.id < ret.id), ZERO)
            debt = credit_debt_part(sale, amount, prior_by_sale[ret.sale_id])
            prior_by_sale[ret.sale_id] += amount
        door_out = ZERO
        if sale is not None and sale.id in door_sales:
            total_ = D(str(sale.total_amount))
            short = max(ZERO, total_ - D(str(sale.delivery_collected or 0))) if sale.delivery_status == "delivered" else ZERO
            held = max(ZERO, total_ - short - door_remitted.get(sale.id, ZERO) - door_released.get(sale.id, ZERO))
            if sale.delivery_status != "delivered":
                debt = ZERO  # nothing was collected and no debt exists: the whole refund leaves custody
            door_out = min(max(ZERO, amount - debt), held)
            door_released[sale.id] = door_released.get(sale.id, ZERO) + door_out
        # a stand-alone return invoice has no sale to read a line tax from, so the tax it hands back is the figure
        # stored on the return itself: one place, and the ledger cannot book a VAT the till did not refund (#2074)
        tax = refund_tax(ret, sale, sale_items) if sale is not None else D(ret.tax_amount or 0)
        cost = _return_cost(ret, sale_items, meds)
        method = ret.refund_method or "cash"
        d_ = ret.created_at.date() if by_day else None
        rails = return_rails(ret)
        if rails is not None:
            # a split-tender sale's return: each rail carries its own share, the insurer's part rides on the first one
            for m, part in list(rails.items())[1:]:
                extra = agg.setdefault((ret.branch_id, m, d_), {"branch_id": ret.branch_id, "payment_method": m, "sign": -1, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO, "debt": ZERO, "insured": ZERO})
                if by_day:
                    extra["day"] = d_
                extra["total"] += part
            first, first_part = next(iter(rails.items()))
            method, amount = first, first_part + D(str(ret.company_part or 0))
        row = agg.setdefault((ret.branch_id, method, d_), {"branch_id": ret.branch_id, "payment_method": method, "sign": -1, "count": 0, "total": ZERO, "tax": ZERO, "cost": ZERO, "debt": ZERO, "insured": ZERO})
        if by_day:
            row["day"] = d_
        row["count"] += 1
        row["debt"] += debt
        if door_out:
            row["door_out"] = row.get("door_out", ZERO) + door_out
        row["insured"] += D(str(ret.company_part or 0))
        row["total"] += amount
        row["tax"] += tax
        row["cost"] += cost
    return list(agg.values())


def _return_cost(ret: SaleReturn, sale_items: dict, meds: dict) -> Decimal:
    """What the items of one return cost: a strip or tablet handed back off a box line is a share of the box,
    priced against the pack the line was sold under (unit_cost_share).

    Only goods that came back sellable reverse their cost. A damaged, expired or opened unit did not return to
    inventory, so the refund entry must not credit 1200 for it: its cost stays where the sale put it, which is what
    the loss is (#2014). A row written before the condition column was restocked, so NULL reads as sellable."""
    cost = ZERO
    for ri in ret.items:
        if (ri.condition or "sellable") != "sellable":
            continue
        if ri.sale_item_id:
            it = sale_items.get(ri.sale_item_id)
            med = meds.get(ri.medicine_id or (it.medicine_id if it else None))
            # a strip or tablet off a box line costs its share of the box, not the whole box
            per_unit = unit_cost_share(it.unit_cost if it else 0, getattr(it, "unit", None), med, ri.unit,
                                       line=it)
            cost += per_unit * D(ri.quantity)
        else:
            med = meds.get(ri.medicine_id)
            per_unit = unit_cost_share(med.purchase_price or 0, "box", med, ri.unit) if med else ZERO
            cost += per_unit * D(ri.quantity)
    return cost


def returned_profit_by_sale(db: Session, sale_ids: list) -> dict[int, dict]:
    """{sale_id: {"amount", "tax", "cost"}} for every return recorded against those invoices, priced exactly the
    way sale_effects prices a return: the refund amount, the returned share of the sale's tax, and what the
    returned items cost. An invoice's profit net of its returns is
    (total_amount - tax_amount - total_cost) - (amount - tax - cost)."""
    out: dict[int, dict] = {}
    ids = [i for i in sale_ids if i is not None]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        returns = db.query(SaleReturn).options(selectinload(SaleReturn.items)).filter(
            SaleReturn.sale_id.in_(chunk)).all()
        if not returns:
            continue
        sales = {s.id: s for s in db.query(Sale).options(selectinload(Sale.items)).filter(Sale.id.in_(chunk)).all()}
        items_in = {ri.sale_item_id for r in returns for ri in r.items if ri.sale_item_id}
        sale_items = {i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(items_in)).all()} if items_in else {}
        meds_in = {ri.medicine_id for r in returns for ri in r.items if ri.medicine_id}
        meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(meds_in)).all()} if meds_in else {}
        for ret in returns:
            sale = sales.get(ret.sale_id)
            amount = D(str(ret.refund_amount))
            total = D(str(sale.total_amount)) if sale is not None else ZERO
            tax = D(str(sale.tax_amount)) * amount / total if total > 0 else ZERO
            row = out.setdefault(ret.sale_id, {"amount": ZERO, "tax": ZERO, "cost": ZERO})
            row["amount"] += amount
            row["tax"] += tax
            row["cost"] += _return_cost(ret, sale_items, meds)
    return out


def return_profit_effects(db: Session, lo: Optional[datetime], hi: Optional[datetime],
                          branch_id: Optional[int] = None) -> dict:
    """The profit effect of every return recorded in [lo, hi) - no bounds means every return - keyed by sale id,
    with None standing for a return that is not tied to an invoice. Each value is
    {"amount", "tax", "cost"}, priced the way sale_effects prices its -1 rows, so
    (profit of the sales in the window) - (amount - tax - cost of these returns) is the window's profit in the
    ledger. An export that reports a period profit must use this window, not the invoice's whole life."""
    q = db.query(SaleReturn)
    if lo is not None:
        q = q.filter(SaleReturn.created_at >= lo)
    if hi is not None:
        q = q.filter(SaleReturn.created_at < hi)
    if branch_id:
        q = q.filter(SaleReturn.branch_id == branch_id)
    returns = q.options(selectinload(SaleReturn.items)).all()
    out: dict = {}
    if not returns:
        return out
    sale_ids = {r.sale_id for r in returns if r.sale_id}
    sales = ({s.id: s for s in db.query(Sale).options(selectinload(Sale.items))
              .filter(Sale.id.in_(sale_ids)).all()} if sale_ids else {})
    items_in = {ri.sale_item_id for r in returns for ri in r.items if ri.sale_item_id}
    sale_items = {i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(items_in)).all()} if items_in else {}
    meds_in = {ri.medicine_id for r in returns for ri in r.items if ri.medicine_id}
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(meds_in)).all()} if meds_in else {}
    for ret in returns:
        sale = sales.get(ret.sale_id) if ret.sale_id else None
        amount = D(str(ret.refund_amount))
        total = D(str(sale.total_amount)) if sale is not None else ZERO
        tax = D(str(sale.tax_amount)) * amount / total if total > 0 else ZERO
        row = out.setdefault(ret.sale_id, {"amount": ZERO, "tax": ZERO, "cost": ZERO})
        row["amount"] += amount
        row["tax"] += tax
        row["cost"] += _return_cost(ret, sale_items, meds)
    return out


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

    first_refund = first_refund_subquery(db)
    day = refund_day(first_refund)
    rq = (
        db.query(Sale.cashier_id, Sale.total_amount)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        .filter(not_settled_by_returns(db))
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
