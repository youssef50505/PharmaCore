"""Reports: percentages round half up like money. Decimal.quantize defaults to half-even, which showed a 12.25 %
margin as 12.2 and 12.35 % as 12.4."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp(prefix='pharmacore_pct_')) / 'p.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.analytics.report_export import pct_of  # noqa: E402


class PercentRoundingTests(unittest.TestCase):
    def test_half_rounds_up_both_ways(self):
        self.assertEqual(pct_of(Decimal("12.25"), Decimal("100")), Decimal("12.3"))
        self.assertEqual(pct_of(Decimal("12.35"), Decimal("100")), Decimal("12.4"))
        self.assertEqual(pct_of(Decimal("0.05"), Decimal("100")), Decimal("0.1"))

    def test_zero_whole_is_zero(self):
        self.assertEqual(pct_of(Decimal("5"), Decimal("0")), Decimal("0.0"))

    def test_negative_margin(self):
        self.assertEqual(pct_of(Decimal("-12.25"), Decimal("100")), Decimal("-12.3"))

    def test_accepts_floats_without_drift(self):
        self.assertEqual(pct_of(0.1 + 0.2, 1.0), Decimal("30.0"))


if __name__ == "__main__":
    unittest.main()
