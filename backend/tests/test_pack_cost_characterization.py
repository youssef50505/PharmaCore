"""The pack-cost helpers in app.shared.stock, pinned before they move.

These functions decide what one returned unit costs against a line sold in another unit, and how a stock movement
counted in tablets is stamped. They are pure: no session, no ORM. Every branch below is pinned, including the three
refusals in `_size_in_tablets` and the three fallbacks in `unit_cost_share` that keep the line's own cost.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.stock import _size_in_tablets, ledger_tablets, unit_cost_share  # noqa: E402


def med(strips=2, tablets=10):
    return SimpleNamespace(strips_per_box=strips, tablets_per_strip=tablets)


class PackCostCharacterizationTests(unittest.TestCase):
    def test_a_movement_counted_in_tablets_keeps_its_number_and_gets_the_pack(self):
        self.assertEqual(ledger_tablets(med(), 7), {"quantity_change": 7, "units_per_box": 20})

    def test_a_movement_with_no_medicine_is_stamped_with_one(self):
        self.assertEqual(ledger_tablets(None, 7), {"quantity_change": 7, "units_per_box": 1})

    def test_a_box_of_one_strip_is_not_sold_by_strip(self):
        with self.assertRaises(ValueError) as e:
            _size_in_tablets("strip", 10, 10)
        self.assertEqual(str(e.exception), "This medicine is not sold by strip.")

    def test_a_medicine_of_one_tablet_is_not_sold_by_tablet(self):
        with self.assertRaises(ValueError) as e:
            _size_in_tablets("tablet", 1, 1)
        self.assertEqual(str(e.exception), "This medicine is not sold by tablet.")

    def test_an_unknown_unit_is_refused(self):
        with self.assertRaises(ValueError) as e:
            _size_in_tablets("crate", 20, 10)
        self.assertEqual(str(e.exception), "Unknown unit.")

    def test_a_box_sold_line_gives_back_strips_as_a_fraction_of_the_box(self):
        self.assertEqual(unit_cost_share(200, "box", med(), "strip"), 100)

    def test_the_same_unit_keeps_the_line_cost(self):
        self.assertEqual(unit_cost_share(200, "box", med(), "box"), 200)

    def test_an_unknown_unit_on_the_line_keeps_the_line_cost(self):
        self.assertEqual(unit_cost_share(200, "crate", med(), "strip"), 200)

    def test_no_pack_on_the_line_and_no_medicine_keeps_the_line_cost(self):
        self.assertEqual(unit_cost_share(200, "box", None, "strip"), 200)

    def test_the_line_carries_its_own_pack_so_a_later_correction_does_not_move_the_cost(self):
        line = SimpleNamespace(tablets_per_box=20, tablets_per_strip=10)
        self.assertEqual(unit_cost_share(200, "box", med(strips=4, tablets=25), "strip", line=line), 100)


if __name__ == "__main__":
    unittest.main()
