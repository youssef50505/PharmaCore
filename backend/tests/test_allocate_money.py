"""Splitting a whole-invoice amount over its lines: the shares add up exactly, and none is bigger than its own line.

The old rule gave the last line "the rest", which goes negative once the amount is under a piaster per line: 0.06 over
twelve 1.00 lines gave eleven shares of 0.01 and a twelfth of -0.05, so one medicine read 1.05 against a 1.00 line
(issue #1504). Largest remainder keeps both promises at once.
"""
import unittest
from decimal import Decimal

from app.shared.values import allocate_money


class AllocateMoneyTests(unittest.TestCase):
    def check(self, total, weights, expect_sum=None):
        parts = allocate_money(total, weights)
        self.assertEqual(len(parts), len(weights))
        self.assertEqual(sum(parts), Decimal(str(expect_sum if expect_sum is not None else total)))
        for part, weight in zip(parts, [Decimal(str(w)) for w in weights]):
            self.assertLessEqual(part, weight, f"a share of {part} is bigger than its own line of {weight}")
        return parts

    def test_the_issue_cases_no_longer_hand_the_last_line_a_negative_share(self):
        for total, lines in (("0.06", 12), ("0.10", 20), ("0.05", 10)):
            parts = self.check(total, ["1.00"] * lines)
            self.assertEqual(set(parts), {Decimal("0.00"), Decimal("0.01")}, f"{total} over {lines} lines: {parts}")
            self.assertEqual(sum(1 for p in parts if p == Decimal("0.01")), int(Decimal(total) / Decimal("0.01")))

    def test_a_whole_invoice_amount_over_a_tiny_line_does_not_overflow_it(self):
        parts = self.check("1.00", ["1.00"] * 200)  # a 0.5% discount on a 200-line basket
        self.assertEqual(set(parts), {Decimal("0.00"), Decimal("0.01")})
        self.assertEqual(sum(parts), Decimal("1.00"))

    def test_a_round_amount_on_a_short_basket_splits_exactly_as_before(self):
        self.assertEqual(allocate_money("100.00", ["100.00", "50.00", "50.00"]),
                         [Decimal("50.00"), Decimal("25.00"), Decimal("25.00")])

    def test_an_uneven_split_still_adds_up_to_the_piaster(self):
        parts = self.check("10.00", ["33.33", "33.33", "33.34"])
        self.assertEqual(sum(parts), Decimal("10.00"))
        self.assertEqual(parts, [Decimal("3.33"), Decimal("3.33"), Decimal("3.34")])

    def test_a_zero_weight_line_takes_nothing_and_does_not_break_the_sum(self):
        parts = self.check("0.06", ["0", "1.00", "1.00"])
        self.assertEqual(parts[0], Decimal("0"))
        self.assertEqual(sum(parts), Decimal("0.06"))

    def test_a_credit_is_spread_with_the_same_rule(self):
        parts = self.check("-0.06", ["1.00"] * 12)
        self.assertEqual(set(parts), {Decimal("-0.01"), Decimal("0.00")})
        self.assertEqual(sum(parts), Decimal("-0.06"))

    def test_nothing_to_split_or_nothing_to_split_over(self):
        self.assertEqual(allocate_money("0", ["1.00", "2.00"]), [Decimal("0"), Decimal("0")])
        self.assertEqual(allocate_money("5.00", ["0", "0"]), [Decimal("0"), Decimal("0")])


if __name__ == "__main__":
    unittest.main()
