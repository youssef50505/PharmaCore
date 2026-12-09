"""The printed purchase order ends on what the supplier is paid (#2515).

The order is the paper the supplier packs and bills against. It printed the goods alone, so an order of 500.00
carrying 35.00 of tax (7%) read "Total 500.00" on the page while the receipt booked 535.00 onto the supplier, the
statement asked for 535.00 and the purchases report showed a remaining of 535.00 against a total of 500.00.

The figures are a 7% order on purpose: the first draft of this fixture set 7.00 of tax on 25.00 of goods, which is
28%, a rate no order produces, and a gate built on an impossible number proves less than it looks.
"""
from decimal import Decimal

from app.models import PurchaseOrder, PurchaseOrderItem
from app.modules.purchasing import purchases_service


def _order(tax="35.00", qty=10, unit_cost="50.00"):
    po = PurchaseOrder(id=1, po_number="PO-1", tax_amount=Decimal(tax) if tax is not None else None)
    po.items = [PurchaseOrderItem(quantity_ordered=qty, unit_cost=Decimal(unit_cost), unit="box")]
    return po


def test_printed_order_totals_the_goods_plus_the_tax():
    totals = purchases_service.po_document_totals(_order())
    assert totals["goods"] == Decimal("500.00")
    assert totals["tax"] == Decimal("35.00")
    assert totals["total"] == Decimal("535.00")


def test_the_page_ends_on_the_taxed_total():
    rows = purchases_service.po_document_rows(_order())
    labels = [row[2] for row in rows]
    assert labels[-3:] == ["Subtotal", "Tax", "Total"], labels
    assert rows[-3][3] == "500.00"
    assert rows[-2][3] == "35.00"
    assert rows[-1][3] == "535.00", "the printed total still leaves the tax out"


def test_an_order_with_no_tax_prints_no_tax_line_and_totals_the_goods():
    rows = purchases_service.po_document_rows(_order(tax=None))
    assert [row[2] for row in rows][-2:] == ["Subtotal", "Total"]
    assert rows[-1][3] == "500.00"


def test_the_arabic_page_carries_the_same_three_figures():
    rows = purchases_service.po_document_rows(_order(), lang="ar")
    assert [row[2] for row in rows][-3:] == ["الإجمالي قبل الضريبة", "الضريبة", "الإجمالي"]
    # Arabic-Indic digits, the same 535.00
    assert rows[-1][3] == "٥٣٥٫٠٠", rows[-1][3]
