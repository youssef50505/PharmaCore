"""One VAT book: the turnover and the VAT of a period, per tax treatment, read from the sale lines and the returns.

Two reports print this shop's VAT - the monthly one (`/api/reports/vat`) and the treatment book
(`/api/reports/vat-by-treatment`). They used to be computed twice, and they disagreed: the monthly report took its
taxable base from the invoice total, so it carried the exempt turnover inside `taxable_sales` (#1915), and the
treatment book summed `SaleItem.line_total` with no return in the query, so it never subtracted a refund (#1941). On
one month, same database, they printed 6368.50 of taxable turnover against 5388.50. Two books for one shop is the
defect, not either figure: both now read this function and there is no second place a base can be computed.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import Medicine, Sale, SaleReturn, StockMovement
from app.shared.services import D
from app.shared.values import line_net_after_discount, refund_net_by_treatment, refund_tax

TREATMENTS = ("shop", "exempt", "zero")


def _day(value) -> str:
    return str(value)[:10]


def vat_book(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int] = None) -> dict:
    """The period's turnover per treatment and the VAT that goes with it, per day.

    `sales` and `refunds` are net of VAT and split by the treatment the line was sold under; a refund leaves the
    bucket it came out of. `sales_vat` and `refund_vat` are the VAT of those same lines, so the turnover and the tax
    are always on one base - the line's net after its share of the invoice discount (#1942). A line sold before the
    per-line columns has no treatment and was charged the shop rate, so it counts as taxable, which is what it was.
    """
    sales: dict = {}
    refunds: dict = {}
    sales_vat: dict = {}
    refund_vat: dict = {}
    lines = 0
    manual_lines = 0
    manual_turnover = Decimal("0")

    q = (db.query(Sale).options(joinedload(Sale.items))
         .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    for sale in q.all():
        nets = line_net_after_discount(sale)
        if not nets:
            continue
        day = _day(sale.created_at)
        bucket = sales.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
        line_tax = Decimal("0")
        for it in sale.items:
            net = nets.get(it.id)
            if net is None:
                continue
            bucket[it.tax_treatment if it.tax_treatment in bucket else "shop"] += net
            line_tax += D(str(it.tax_amount or 0))
            lines += 1
            if it.tax_reason_code == "owner_manual":
                manual_lines += 1
                manual_turnover += net
        # a sale written before the per-line columns carries its tax on the invoice, not on the lines: it was charged
        # the shop rate, so the invoice figure is the VAT of the same book (and `refund_tax` pro-rates it the same way)
        sales_vat[day] = sales_vat.get(day, Decimal("0")) + (line_tax if line_tax > 0
                                                            else D(str(getattr(sale, "tax_amount", 0) or 0)))

    rq = (db.query(SaleReturn).options(joinedload(SaleReturn.items))
          .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        rq = rq.filter(SaleReturn.branch_id == branch_id)
    for ret in rq.all():
        if ret.sale is None:
            # A return invoice raised on its own names no sale line, but the medicines it gives back still say which
            # treatment they were sold under, so the refund leaves those buckets (#2077). Taking it off the taxable
            # base is how a bill of 200.00 taxable and 100.00 exempt, with the exempt line given back, came out as
            # 100.00 taxable against 28.00 of tax - 28% on a 14% sale.
            bucket = refunds.setdefault(_day(ret.created_at), {t: Decimal("0") for t in TREATMENTS})
            for ri in ret.items:
                med = db.query(Medicine).filter(Medicine.id == ri.medicine_id).first() if ri.medicine_id else None
                treatment = getattr(med, "tax_treatment", None) if med is not None else None
                bucket[treatment if treatment in bucket else "shop"] += D(str(ri.amount or 0))
            refund_vat[_day(ret.created_at)] = (refund_vat.get(_day(ret.created_at), Decimal("0"))
                                                + D(str(getattr(ret, "tax_amount", 0) or 0)))  # temporary until #2135
            continue
        day = _day(ret.created_at)
        bucket = refunds.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
        for treatment, value in refund_net_by_treatment(ret, ret.sale).items():
            bucket[treatment] += value
        refund_vat[day] = refund_vat.get(day, Decimal("0")) + refund_tax(ret, ret.sale)

    # A whole-invoice refund writes no return row: the invoice is marked refunded and every line comes back. Its lines
    # still carry the treatments they were sold under, so the refund leaves those buckets instead of landing on the
    # taxable one - which is what turned a mixed bill into 100.00 of taxable against 28.00 of tax (#2077). The day is
    # the refund day, the same day the ledger and the report date the refund by (accounting.sale_effects).
    refund_day = (db.query(StockMovement.reference_id.label("sale_id"),
                           func.min(StockMovement.created_at).label("at"))
                  .filter(StockMovement.reference_type == "REFUND")
                  .group_by(StockMovement.reference_id).subquery())
    wq = (db.query(Sale, refund_day.c.at).outerjoin(refund_day, refund_day.c.sale_id == Sale.id)
          .options(joinedload(Sale.items)).filter(Sale.status == "refunded"))
    if branch_id:
        wq = wq.filter(Sale.branch_id == branch_id)
    for sale, refunded_at in wq.all():
        if db.query(SaleReturn.id).filter(SaleReturn.sale_id == sale.id).first():
            continue  # its return rows already placed it, bucket by bucket
        at = refunded_at or sale.created_at
        if not at or not (lo <= at < hi):
            continue
        nets = line_net_after_discount(sale)
        if not nets:
            continue
        day = _day(at)
        bucket = refunds.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
        line_tax = Decimal("0")
        for it in sale.items:
            net = nets.get(it.id)
            if net is None:
                continue
            bucket[it.tax_treatment if it.tax_treatment in bucket else "shop"] += net
            line_tax += D(str(it.tax_amount or 0))
        refund_vat[day] = refund_vat.get(day, Decimal("0")) + (line_tax if line_tax > 0
                                                               else D(str(sale.tax_amount or 0)))

    return {"sales": sales, "refunds": refunds, "sales_vat": sales_vat, "refund_vat": refund_vat,
            "lines": lines, "manual": {"lines": manual_lines, "turnover": manual_turnover}}


def period_totals(book: dict) -> dict:
    """The same book summed over its days: turnover per treatment and the VAT, both net of the returns."""
    turnover = {t: Decimal("0") for t in TREATMENTS}
    for day in book["sales"].values():
        for t in TREATMENTS:
            turnover[t] += day.get(t, Decimal("0"))
    for day in book["refunds"].values():
        for t in TREATMENTS:
            turnover[t] -= day.get(t, Decimal("0"))
    vat = sum(book["sales_vat"].values(), Decimal("0")) - sum(book["refund_vat"].values(), Decimal("0"))
    return {"turnover": turnover, "vat": vat, "lines": book["lines"], "manual": book["manual"]}


def empty_day() -> dict:
    return {t: Decimal("0") for t in TREATMENTS}


def month_bounds(first: date, last: date) -> tuple:
    return (datetime.combine(first, datetime.min.time()),
            datetime.combine(last + timedelta(days=1), datetime.min.time()))
