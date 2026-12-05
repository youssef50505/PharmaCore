"""The exported invoice PDF has to name the unit on every line.

A quantity on its own cannot say what was sold: 5 boxes of 20 and 5 strips of 10 are the same "5" and different
amounts of medicine. The printed slip already names the unit; the PDF a customer or an insurer receives printed a
bare count next to the price.
"""
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.services import _sale_receipt_rows, build_sale_receipt_pdf  # noqa: E402


def item(qty, unit):
    return SimpleNamespace(medicine_name_en="Panadol Extra", batch_number="B-1", quantity=qty, unit=unit,
                           unit_price=50.0, line_total=qty * 50.0)


def sale(**kw):
    base = dict(items=[], subtotal=250.0, discount_amount=0.0, tax_amount=0.0, total_amount=250.0,
                amount_paid=250.0, change_amount=0.0, payment_method="cash", status="completed",
                invoice_number="INV-2026-0001", created_at=datetime(2026, 12, 1, 12, 0))
    base.update(kw)
    return SimpleNamespace(**base)


def qty_cell(qty, unit):
    return _sale_receipt_rows(sale(items=[item(qty, unit)]))[0][2]


class TestInvoiceLineNamesItsUnit:

    def test_a_box_line_says_boxes(self):
        assert qty_cell(5, "box") == "5 boxes"

    def test_one_box_is_singular(self):
        assert qty_cell(1, "box") == "1 box"

    def test_a_strip_line_says_strips(self):
        assert qty_cell(3, "strip") == "3 strips"

    def test_a_tablet_line_says_tablets(self):
        assert qty_cell(4, "tablet") == "4 tablets"

    def test_a_line_stored_before_the_unit_existed_reads_as_boxes(self):
        # every older sale line was sold in boxes; the column defaults to "box" but rows written before it read NULL
        assert qty_cell(2, None) == "2 boxes"

    def test_the_price_and_total_columns_are_untouched(self):
        row = _sale_receipt_rows(sale(items=[item(5, "box")]))[0]
        assert row[3] == "50.00"
        assert row[4] == "250.00"

    def test_the_summary_rows_keep_their_shape(self):
        rows = _sale_receipt_rows(sale(items=[item(5, "box")]))
        assert ["", "", "", "TOTAL", "250.00 EGP"] in rows

    def test_the_pdf_builds(self):
        pdf = build_sale_receipt_pdf(sale(items=[item(5, "box")]), {"pharmacy_name_en": "PharmaCore"})
        assert pdf.startswith(b"%PDF")
