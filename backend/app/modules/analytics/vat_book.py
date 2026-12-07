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

from sqlalchemy.orm import Session, joinedload

from app.models import Sale, SaleReturn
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
        if ret.sale is None:  # a stand-alone return invoice: there are no sale lines to read a treatment from
            continue
        day = _day(ret.created_at)
        bucket = refunds.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
        for treatment, value in refund_net_by_treatment(ret, ret.sale).items():
            bucket[treatment] += value
        refund_vat[day] = refund_vat.get(day, Decimal("0")) + refund_tax(ret, ret.sale)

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
