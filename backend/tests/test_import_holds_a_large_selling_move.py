"""The import's guard has to measure the price the customer pays, not only the official one.

`is_large` reads the official percentage (`prices.py:54`), so a file that moves the official price 5% and halves the
selling price passed as "large change: no". This is the measured case, held where it is decided.
"""
import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.modules.catalog.importing.matching import MedSnap  # noqa: E402
from app.modules.catalog.importing.planner import PlanItem, _price_for_update  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402


def snap(official="100", selling="100"):
    return MedSnap(id=1, name_en="Test", official_price=Decimal(official), selling_price=Decimal(selling))


class LargeSellingMoveIsHeldTests(unittest.TestCase):
    def test_the_measured_case_official_5_and_selling_minus_80_is_held(self):
        item = PlanItem("update", [1], "Test")
        _price_for_update(snap(), {"official_price": Decimal("105"), "selling_price": Decimal("20")},
                          ImportOptions(overwrite=True), item)
        self.assertIsNone(item.price, "a -80% shelf price was planned through")
        self.assertIn("20", item.held_price)
        self.assertIn("selling", item.held_price)
        self.assertEqual([i.code for i in item.issues].count("large_price_change"), 1, "one hold, not two")

    def test_a_small_selling_move_still_plans(self):
        item = PlanItem("update", [1], "Test")
        _price_for_update(snap(), {"official_price": Decimal("105"), "selling_price": Decimal("100")},
                          ImportOptions(overwrite=True), item)
        self.assertIsNotNone(item.price)

    def test_the_caller_can_approve_it(self):
        item = PlanItem("update", [1], "Test")
        _price_for_update(snap(), {"official_price": Decimal("105"), "selling_price": Decimal("20")},
                          ImportOptions(overwrite=True, allow_large_price_changes=True), item)
        self.assertIsNotNone(item.price, "an approved large move is applied")
        self.assertFalse(item.held_price)

    def test_both_moves_large_are_one_hold_naming_both(self):
        item = PlanItem("update", [1], "Test")
        _price_for_update(snap(), {"official_price": Decimal("300"), "selling_price": Decimal("20")},
                          ImportOptions(overwrite=True), item)
        self.assertIsNone(item.price)
        self.assertIn("official", item.held_price)
        self.assertIn("selling", item.held_price)
        self.assertEqual([i.code for i in item.issues].count("large_price_change"), 1, "one hold, not two")


if __name__ == "__main__":
    unittest.main()
