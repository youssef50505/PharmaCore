"""money_float never surfaces -0.0: a refund whose tax exactly cancels a sale's must read 0.0, not -0.0
(seen as "net_tax_due": -0.0 in the VAT report). Pure helper unit test, no database."""
import math
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.services import D, money_float  # noqa: E402


class MoneyFloatTests(unittest.TestCase):
    def test_negative_zero_is_normalized(self):
        for v in ("-0.004", "-0.0000001", "0", "0.00", "-0.0"):
            f = money_float(D(v))
            self.assertEqual(f, 0.0)
            self.assertEqual(math.copysign(1, f), 1.0, v)  # JSON would print -0.0 otherwise

    def test_nonzero_values_pass_through(self):
        self.assertEqual(money_float(D("1.005")), 1.01)  # rounding behavior unchanged
        self.assertEqual(money_float(D("-2.50")), -2.5)
        self.assertEqual(money_float(D("42")), 42.0)


if __name__ == "__main__":
    unittest.main()
