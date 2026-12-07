"""The slip says what the bill's VAT is, in the shape the bill has.

An all-exempt bill is the ordinary bill in a pharmacy, and the mark on a line is only worth printing where it separates
one line from another: fifteen exempt items each followed by "(exempt)" reads like a program's output, not a document.
So a bill of one kind says it once at the bill level, a mixed bill marks the lines that differ, and a bill entirely at
the shop rate says nothing because the tax line already carries the figure.
"""
import unittest
from types import SimpleNamespace as NS

from app.shared.pdf import _sale_receipt_rows, _tax_statement


def _item(name, treatment, line_total, price, qty=1):
    return NS(medicine_name_en=name, medicine_name_ar=name, batch_number="B1", sold_unit="box",
              sold_quantity=qty, quantity=qty, unit="box", sold_unit_price=price, unit_price=price,
              line_total=line_total, tax_treatment=treatment, discount_amount=0)


def _sale(items):
    subtotal = sum(i.line_total for i in items)
    return NS(items=items, subtotal=subtotal, discount_amount=0, tax_amount=0, total_amount=subtotal,
              wallet_fee=0, claim=None, amount_paid=subtotal, change_amount=0, payments=None,
              payment_method="cash", status="completed")


def _names(sale, lang="en"):
    return [r[0] for r in _sale_receipt_rows(sale, lang) if r[0]]


def _statement(sale, lang="en"):
    return _tax_statement(sale, lang == "ar", "Helvetica", 0, False)


class ReceiptNamesTheTreatmentTests(unittest.TestCase):
    def test_a_mixed_bill_marks_the_lines_that_differ(self):
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68),
                      _item("Sunscreen SPF50", "shop", 180, 180),
                      _item("Zero Rated Item", "zero", 50, 50)])
        self.assertEqual(_names(sale), ["Panadol Extra (exempt)", "Sunscreen SPF50", "Zero Rated Item (zero-rated)"])
        self.assertEqual(len(_statement(sale)), 2, "the sentence that explains the tax figure, plus its spacer")

    def test_a_mixed_bill_marks_the_lines_in_arabic_too(self):
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68),
                      _item("Sunscreen SPF50", "shop", 180, 180),
                      _item("Zero Rated Item", "zero", 50, 50)])
        names = _names(sale, "ar")
        self.assertIn("(معفى)", names[0], names)
        self.assertNotIn("(", names[1], names)
        self.assertIn("(صفر٪)", names[2], names)

    def test_an_all_exempt_bill_marks_no_line_and_says_it_once(self):
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68), _item("Augmentin 1g", "exempt", 165, 165)])
        self.assertEqual(_names(sale), ["Panadol Extra", "Augmentin 1g"])
        self.assertEqual(len(_statement(sale)), 2)

    def test_an_all_shop_bill_marks_no_line_and_says_nothing(self):
        sale = _sale([_item("Sunscreen SPF50", "shop", 180, 180)])
        self.assertEqual(_names(sale), ["Sunscreen SPF50"])
        self.assertEqual(_statement(sale), [])

    def test_a_line_with_no_treatment_recorded_prints_as_the_shop_rate(self):
        # A line sold before the treatment was recorded carries NULL, and every read path treats that as the shop rate
        # rather than inventing an exemption (#1683). The paper says the same thing.
        sale = _sale([_item("Old Line", None, 100, 100), _item("Panadol Extra", "exempt", 68, 68)])
        self.assertEqual(_names(sale), ["Old Line", "Panadol Extra (exempt)"])

    def test_a_mixed_bill_names_what_the_tax_line_covers(self):
        # The bill can hold exempt lines and zero-rated lines at once, so the sentence has to cover both: a note that
        # names only the exempt ones leaves the zero-rated line on the same bill unexplained.
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68),
                      _item("Sunscreen SPF50", "shop", 180, 180),
                      _item("Zero Rated Item", "zero", 50, 50)])
        note = _statement(sale)
        self.assertEqual(len(note), 2)
        self.assertEqual(note[1].text, "VAT applies to taxable items only")

    def test_the_bill_line_states_the_treatment_and_not_the_kind_of_product(self):
        # The bill line is about the tax treatment. "(medicines)" is a claim about what the goods are, and an exempt
        # cosmetic would make it a false one; the reason behind an exemption belongs in the VAT return, not here.
        sale = _sale([_item("Panadol Extra", "exempt", 68, 68)])
        note = _statement(sale)
        self.assertEqual(len(note), 2)
        self.assertEqual(note[1].text, "Tax: exempt")


if __name__ == "__main__":
    unittest.main()
