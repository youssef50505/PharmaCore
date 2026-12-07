"""The slip names each line's treatment, in both languages.

A customer holding a bill of exempt medicine has to be able to read why there is no VAT on it, and in a pharmacy an
all-exempt bill is the ordinary case. The paper used to say nothing on such a bill and only carried a note on a mixed
one. `zero-rated` is also a different statement from `exempt` on a return, so the line names both, and a shop-rate line
stays unmarked because that is the ordinary case.
"""
import unittest
from types import SimpleNamespace as NS

from app.shared.pdf import _sale_receipt_rows


def _item(name, treatment, line_total, price, qty=1):
    return NS(medicine_name_en=name, medicine_name_ar=name, batch_number="B1", sold_unit="box",
              sold_quantity=qty, quantity=qty, unit="box", sold_unit_price=price, unit_price=price,
              line_total=line_total, tax_treatment=treatment, discount_amount=0)


def _sale(items):
    subtotal = sum(i.line_total for i in items)
    return NS(items=items, subtotal=subtotal, discount_amount=0, tax_amount=0, total_amount=subtotal,
              wallet_fee=0, claim=None, amount_paid=subtotal, change_amount=0, payments=None,
              payment_method="cash", status="completed")


class ReceiptNamesTheTreatmentTests(unittest.TestCase):
    def test_each_line_names_its_treatment_in_english(self):
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68),
                      _item("Sunscreen SPF50", "shop", 180, 180),
                      _item("Zero Rated Item", "zero", 50, 50)])
        names = [r[0] for r in _sale_receipt_rows(sale, "en") if r[0]]
        self.assertEqual(names, ["Panadol Extra (exempt)", "Sunscreen SPF50", "Zero Rated Item (zero-rated)"])

    def test_each_line_names_its_treatment_in_arabic(self):
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68),
                      _item("Sunscreen SPF50", "shop", 180, 180),
                      _item("Zero Rated Item", "zero", 50, 50)])
        names = [r[0] for r in _sale_receipt_rows(sale, "ar") if r[0]]
        self.assertIn("(معفى)", names[0], names)
        self.assertNotIn("(", names[1], names)
        self.assertIn("(صفر٪)", names[2], names)

    def test_a_line_with_no_treatment_recorded_prints_as_the_shop_rate(self):
        # A line sold before the treatment was recorded carries NULL, and every read path treats that as the shop rate
        # rather than inventing an exemption (#1683). The paper says the same thing.
        sale = _sale([_item("Old Line", None, 100, 100)])
        names = [r[0] for r in _sale_receipt_rows(sale, "en") if r[0]]
        self.assertEqual(names, ["Old Line"])


if __name__ == "__main__":
    unittest.main()
