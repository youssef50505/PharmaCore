"""Which day a refund belongs to: the sale's first REFUND stock movement, or the day the invoice was refunded.

One rule, one home. It was written by hand in seven places across six modules, and the copy in the owner's card had
lost the half that says an invoice settled through returns is booked per return: an invoice of 300 paid back as 150
yesterday and 150 today was counted as one whole refund on the sale day, with nothing on the day the drawer paid out
(#2175). Issue #2176 lists the sites that still repeat the rule.

    first_refund = first_refund_subquery(db)          # sale_id -> its earliest REFUND movement
    day = refund_day(first_refund)                    # the day the money went back
    ... .filter(Sale.status == "refunded", day >= lo, day < hi)
    ... .filter(not_settled_by_returns(db))           # that invoice is booked per return instead
"""
from sqlalchemy import func

from app.models import Sale, SaleReturn, StockMovement


def first_refund_subquery(db):
    """sale_id -> the time of that invoice's earliest REFUND stock movement, one row per invoice that has one."""
    return (db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
            .filter(StockMovement.reference_type == "REFUND")
            .group_by(StockMovement.reference_id)
            .subquery())


def refund_day(first_refund):
    """The day the money went back: the first REFUND movement, or the day the invoice was refunded.

    Never the sale day. The old fallback was `Sale.created_at`, and it fabricated a date: a sale refunded in February
    with no movement behind it was read as a refund on the day of the sale, so the reversal landed in the sale's month
    and a closed month was rewritten after its return had been filed (#2154). When neither the movement nor
    `Sale.refunded_at` says a day, the answer is `NULL` - the date is unknown, and the report counts it as unknown
    instead of placing it somewhere it never happened."""
    return func.coalesce(first_refund.c.at, Sale.refunded_at)


def not_settled_by_returns(db):
    """The filter that keeps an invoice settled through returns out of the whole-invoice path: each of its returns
    is booked on its own day instead."""
    return ~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists()


def undated_refunds(db, branch_id=None, lo=None, hi=None) -> int:
    """Refunded invoices with no day to place the reversal on: no REFUND movement and no `Sale.refunded_at`.

    They cannot be booked anywhere - placing them on the sale day is what #2154 removed - so every report that shows
    refunds counts them here and says the number out loud instead of dropping them silently."""
    first_refund = first_refund_subquery(db)
    q = (db.query(func.count(Sale.id))
         .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
         .filter(Sale.status == "refunded", Sale.refunded_at.is_(None), first_refund.c.at.is_(None)))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if lo is not None:  # the sale's own month: an undated refund belongs to the month of the sale it undoes
        q = q.filter(Sale.created_at >= lo)
    if hi is not None:
        q = q.filter(Sale.created_at < hi)
    return int(q.scalar() or 0)
