"""A money value written into a column keeps exactly the digits that column holds (#2543).

Money is two decimals and Price is four, and both are written from the same kind of Decimal, so the rounding has to
follow the column rather than the caller. These tests take the real column objects: a value with more digits than the
column holds is rounded to the column's own scale, in both directions, and a Price is never rounded to the cent.
"""
import unittest
from decimal import Decimal

from app.models import Medicine, MedicineBatch, Sale
from app.shared.values import money_for_column


class MoneyColumnPrecisionTests(unittest.TestCase):
    def test_a_money_column_rounds_to_the_cent(self):
        self.assertEqual(money_for_column(Sale.total_amount, Decimal("12.34565")), Decimal("12.35"))
        self.assertEqual(money_for_column(Sale.total_amount, Decimal("0.1") + Decimal("0.2")), Decimal("0.30"))

    def test_a_price_column_keeps_its_fourth_decimal(self):
        self.assertEqual(money_for_column(Medicine.selling_price, Decimal("12.34565")), Decimal("12.3457"))
        self.assertEqual(money_for_column(MedicineBatch.purchase_price, Decimal("0.00005")), Decimal("0.0001"))

    def test_the_same_value_rounds_differently_for_the_two_families(self):
        # one value, two columns: the cent for money, the fourth decimal for a price. Fifty-three call sites each
        # choosing this by hand is how a price ends up truncated to the cent.
        value = Decimal("68.12345")
        self.assertEqual(money_for_column(Sale.total_amount, value), Decimal("68.12"))
        self.assertEqual(money_for_column(Medicine.selling_price, value), Decimal("68.1235"))

    def test_a_float_input_is_taken_at_its_printed_digits_not_its_binary_noise(self):
        self.assertEqual(money_for_column(Sale.total_amount, 0.1), Decimal("0.10"))

    def test_half_a_piastre_rounds_up_not_to_even(self):
        self.assertEqual(money_for_column(Sale.total_amount, Decimal("2.675")), Decimal("2.68"))
