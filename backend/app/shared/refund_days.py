"""Which day a refund belongs to: the sale's first REFUND stock movement, falling back to the sale day.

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
    """The day the money went back: the first REFUND movement, or the sale day when none was recorded."""
    return func.coalesce(first_refund.c.at, Sale.created_at)


def not_settled_by_returns(db):
    """The filter that keeps an invoice settled through returns out of the whole-invoice path: each of its returns
    is booked on its own day instead."""
    return ~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists()
