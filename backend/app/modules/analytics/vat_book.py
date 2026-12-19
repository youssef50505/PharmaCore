"""One VAT book: the turnover and the VAT of a period, per tax treatment, read from the sale lines and the returns.

Two reports print this shop's VAT - the monthly one (`/api/reports/vat`) and the treatment book
(`/api/reports/vat-by-treatment`). They used to be computed twice, and they disagreed: the monthly report took its
taxable base from the invoice total, so it carried the exempt turnover inside `taxable_sales` (#1915), and the
treatment book summed `SaleItem.line_total` with no return in the query, so it never subtracted a refund (#1941). On
one month, same database, they printed 6368.50 of taxable turnover against 5388.50. Two books for one shop is the
defect, not either figure: both now read this function and there is no second place a base can be computed.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.models import Sale, SaleItem, SaleReturn, SaleReturnItem
from app.shared.refund_days import first_refund_subquery, not_settled_by_returns, refund_day
from app.shared.services import D
from app.shared.values import line_net_after_discount, refund_net_by_treatment, refund_tax

TREATMENTS = ("shop", "exempt", "zero")


class _LineRow:
    """The fields of a sale line this book reads, as a stand-in for the ORM row: a month of lines then costs a tuple
    each instead of a hydrated object. Attribute names match SaleItem's, so every rule below reads it unchanged."""
    __slots__ = ("id", "line_total", "tax_treatment", "tax_amount", "tax_reason_code")

    def __init__(self, id, line_total, tax_treatment, tax_amount, tax_reason_code):
        self.id = id
        self.line_total = line_total
        self.tax_treatment = tax_treatment
        self.tax_amount = tax_amount
        self.tax_reason_code = tax_reason_code


class _SaleRow:
    """An invoice of the period: the fields the book reads off the sale itself, plus its lines."""
    __slots__ = ("id", "created_at", "total_amount", "tax_amount", "status", "items")

    def __init__(self, id, created_at, total_amount, tax_amount, status):
        self.id = id
        self.created_at = created_at
        self.total_amount = total_amount
        self.tax_amount = tax_amount
        self.status = status
        self.items = []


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

    # only the invoices whose goods stayed sold. A sale refunded whole through the refund flow puts its goods back on
    # the shelf (`_put_sale_item_back` plus a `refund` stock movement) and writes no SaleReturn row, so it contributes
    # nothing to the base: adding it and subtracting it again would take it off twice (measured -100.00 on a 100.00
    # invoice), and adding it alone reports turnover and VAT for goods the shop no longer sold (#2121, #2133). The
    # return side below is what takes a partial return out of the bucket it was sold under.
    # The day a refund belongs to is the sale's first REFUND stock movement, or the sale day when none was recorded
    # (`app/shared/refund_days.py`, #2179). It has one home so the book and the reports cannot date a refund
    # differently (#2175, #2176).
    first_refund = first_refund_subquery(db)
    refund_at = refund_day(first_refund)
    # Columns, not ORM entities: the month's invoices and their lines were hydrated as ~14k Sale and ~46k SaleItem
    # objects to read five fields off each, and that was 1.9 s of the 1.94 s this function costs on a month (measured
    # on a one-year pharmacy, 170k sales). The arithmetic below is unchanged - it reads the same attribute names.
    q = (db.query(Sale.id, Sale.created_at, Sale.total_amount, Sale.tax_amount, Sale.status)
         .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    sold = [_SaleRow(*row) for row in q.all()]
    if sold:
        lines_q = (db.query(SaleItem.sale_id, SaleItem.id, SaleItem.line_total, SaleItem.tax_treatment,
                            SaleItem.tax_amount, SaleItem.tax_reason_code)
                   .filter(SaleItem.sale_id.in_([s.id for s in sold])))
        by_sale: dict = {}
        for sid, iid, line_total, treatment, line_tax, reason in lines_q:
            by_sale.setdefault(sid, []).append(_LineRow(iid, line_total, treatment, line_tax, reason))
        for row in sold:
            row.items = by_sale.get(row.id, [])
    # ...but only the refunded invoices that no return speaks for. A return made with the invoice writes a
    # `SaleReturn` row and flips the sale to `refunded`, and that row already takes the goods out of the bucket they
    # were sold under (the return side below). Skipping the sale as well takes the same line off twice: measured
    # -200.00 turnover and -28.00 VAT on a 200.00 + 28.00 invoice returned whole (#2140).
    refunded = {s.id for s in sold if s.status == "refunded"}
    has_return = ({sid for (sid,) in db.query(SaleReturn.sale_id)
                   .filter(SaleReturn.sale_id.in_(refunded)).distinct().all() if sid} if refunded else set())
    for sale in sold:
        # ...and a refunded invoice stays in the month it was sold in: the reversal is booked on the day the money
        # went back, below (#2202). No refund is undated - the rule falls back to the sale day - so no invoice is
        # dropped from the book.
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

    rq = (db.query(SaleReturn).options(joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
          .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        rq = rq.filter(SaleReturn.branch_id == branch_id)
    returns = rq.all()
    # the sale line every return line names, in one query: a return invoice has no sale of its own, and this is the
    # only thing that says which bucket it came out of and what VAT the customer paid on it (#1992, #2074)
    items_in = {ri.sale_item_id for ret in returns for ri in ret.items if ri.sale_item_id}
    sale_items = {i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(items_in)).all()} if items_in else {}
    for ret in returns:
        # a return invoice is neither a sale nor a line of one, and it used to be skipped here: its refund left the
        # taxable bucket in the monthly report and vanished from the treatment book, two reports parting ways on the
        # same return (#2005). Its lines name the sale lines they came back off, so it leaves the bucket it was sold
        # under and carries that line's VAT, exactly as a return made with the invoice does.
        day = _day(ret.created_at)
        bucket = refunds.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
        for treatment, value in refund_net_by_treatment(ret, ret.sale, sale_items).items():
            bucket[treatment] += value
        refund_vat[day] = refund_vat.get(day, Decimal("0")) + refund_tax(ret, ret.sale, sale_items)

    # a whole-invoice refund (`POST /api/sales/{id}/refund`) writes no SaleReturn row, so nothing above speaks for
    # it. Dropping the sale from the book made a February refund rewrite November: the sale vanished from the month
    # it was sold in and no month carried the reversal, so the monthly report and the treatment book printed two
    # different Novembers (#2202). The sale keeps its month; the reversal lands on the day its drawer paid it back.
    back_q = (db.query(Sale, refund_at.label("paid_at")).options(joinedload(Sale.items))
              .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
              .filter(Sale.status == "refunded", refund_at >= lo, refund_at < hi,
                      not_settled_by_returns(db)))
    if branch_id:
        back_q = back_q.filter(Sale.branch_id == branch_id)
    backs = back_q.all()
    if backs:
        for sale, paid_at in backs:
            # `not_settled_by_returns` keeps out every invoice a return row already speaks for: that row took the
            # goods out of the bucket they were sold under, on the return's own day.
            nets = line_net_after_discount(sale)
            if not nets:
                continue
            day = _day(paid_at)
            bucket = refunds.setdefault(day, {t: Decimal("0") for t in TREATMENTS})
            line_tax = Decimal("0")
            for it in sale.items:
                net = nets.get(it.id)
                if net is None:
                    continue
                bucket[it.tax_treatment if it.tax_treatment in bucket else "shop"] += net
                line_tax += D(str(it.tax_amount or 0))
            refund_vat[day] = refund_vat.get(day, Decimal("0")) + (line_tax if line_tax > 0
                                                                  else D(str(getattr(sale, "tax_amount", 0) or 0)))

    # A refunded invoice the drawer never took a REFUND stock movement for is dated by the rule's fallback, the sale
    # day. The fallback is not a fix, it is the mark of a defect (a refund paid back without putting the goods back on
    # the shelf), so the book counts them and the report prints the count. Zero is the healthy reading and the key is
    # left out then, so a shop with no such row sees nothing new.
    undated_q = (db.query(func.count(Sale.id))
                 .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
                 .filter(Sale.status == "refunded", first_refund.c.at.is_(None),
                         Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        undated_q = undated_q.filter(Sale.branch_id == branch_id)

    return {"sales": sales, "refunds": refunds, "sales_vat": sales_vat, "refund_vat": refund_vat,
            "lines": lines, "manual": {"lines": manual_lines, "turnover": manual_turnover},
            "refunds_without_stock_movement": int(undated_q.scalar() or 0)}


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
