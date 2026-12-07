"""The VAT that comes back when part of a purchase goes back to the supplier (#QC).

One rule, one home. The receipt books the order's tax: `ledger.py` debits 2100 with it and `purchases_service.py`
adds it to what the supplier is owed. Every return therefore gives back the tax of the goods that went back, at the
same proportion - and it has to be the same proportion on every screen that can send goods back. It was written in
`suppliers_service` alone, and the expiry screen priced only the goods, so a return of 1000.00 of goods carrying
28.00 of tax left the tax claimed as input VAT and the payable account at -28.00 (measured on `dafe306`, and on
`29536ce` before it).

Both callers name this function: `suppliers_service.return_to_supplier` and `stock_service`'s expiry action.
"""
import logging
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import MedicineBatch, PurchaseOrder, SupplierCreditNote
from app.shared.services import D, money_round

logger = logging.getLogger(__name__)


def tax_share_of_return(db: Session, batch: MedicineBatch, amount) -> Decimal:
    """The VAT that comes off when part of an order goes back to the supplier (issue 242, #1878).

    The order carries one tax figure for the whole invoice (`po.tax_amount`) and the receipts load it as the goods
    arrive, so a return gives back the tax of the goods that went back at the same proportion: the base is the whole
    order, never what has arrived so far. Dividing by what arrived made the same box carry a different tax depending
    on when the rest of the order landed, and it charged the pharmacy for VAT it never claimed.

    The share is the tax's proportion of the returned value out of the order's value - the same proportion as the
    quantity, measured in money so a return of loose tablets is priced exactly. `left` is a safety barrier, not the
    rule: the rule keeps the total at or under the order's tax by itself, so reaching the barrier means the returned
    quantities and the money disagree upstream. It speaks instead of quietly trimming the figure.
    """
    if not batch.purchase_order_id:
        return Decimal("0")
    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == batch.purchase_order_id).first()
    if not po or not po.tax_amount:
        return Decimal("0")
    order_value = sum((D(i.quantity_ordered or 0) * D(i.unit_cost or 0)) for i in (po.items or []))
    if order_value <= 0:
        return Decimal("0")
    share = money_round(D(po.tax_amount) * D(amount) / order_value)
    already = sum(
        (D(n.tax_amount or 0) for n in db.query(SupplierCreditNote)
         .filter(SupplierCreditNote.purchase_order_id == po.id).all()),
        Decimal("0"),
    )
    left = D(po.tax_amount) - already
    if share > left:
        logger.warning(
            "credit note tax %s exceeds the %s left on order %s: the returned value is more than the order's goods",
            share, left, po.po_number,
        )
        return money_round(max(Decimal("0"), left))
    return share
