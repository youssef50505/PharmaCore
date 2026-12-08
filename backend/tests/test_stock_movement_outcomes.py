"""Every stock movement type in the code has a declared outcome in the books.

The gap #2299 found was not a missing line: it was a movement type nobody had decided about. A batch typed onto the
shelf posted `purchase` with no purchase order, which the receipt entries skip (they need a PO) and the stock
adjustments skip (they only listed `adjustment_in`), so the shelf grew and the inventory account did not.

This test reads the table the ledger declares (`ledger.MOVEMENT_LEDGER_OUTCOME`) and the movement types the code
actually writes. A new type that ships without a decision fails here instead of leaving a silent hole in 1200.
"""
import re
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.modules.finance.ledger import MOVEMENT_LEDGER_OUTCOME  # noqa: E402

WRITTEN = re.compile(r'movement_type\s*=\s*"([a-z_]+)"')


def written_types() -> set:
    found = set()
    for path in (BACKEND / "app").rglob("*.py"):
        found.update(WRITTEN.findall(path.read_text(encoding="utf-8")))
    return found


class StockMovementOutcomes(unittest.TestCase):
    def test_every_movement_type_the_code_writes_has_a_declared_outcome(self):
        written = written_types()
        self.assertTrue(written, "the scan found no movement types at all: the pattern or the path is wrong")
        undeclared = sorted(written - set(MOVEMENT_LEDGER_OUTCOME))
        self.assertEqual([], undeclared,
                         f"a stock movement type with no decided outcome in the books: {undeclared}")

    def test_the_stock_adjustment_screen_only_accepts_declared_types(self):
        """The screen takes its type from the request body, so the set it accepts is part of the same decision."""
        source = (BACKEND / "app/modules/inventory/stock_service.py").read_text(encoding="utf-8")
        accepted = set(re.findall(r'payload\.movement_type (?:==|in) \(?"([a-z_]+)"', source))
        accepted |= set(re.findall(r'payload\.movement_type in \(([^)]*)\)', source)[0].replace('"', "").replace(" ", "").split(",")) \
            if 'payload.movement_type in (' in source else set()
        self.assertTrue(accepted, "no accepted movement types found on the adjustment screen")
        self.assertEqual(set(), accepted - set(MOVEMENT_LEDGER_OUTCOME),
                         f"the screen accepts a type the ledger has no outcome for: {sorted(accepted - set(MOVEMENT_LEDGER_OUTCOME))}")

    def test_no_outcome_is_left_empty(self):
        for kind, outcome in MOVEMENT_LEDGER_OUTCOME.items():
            self.assertTrue(outcome.strip(), f"{kind} has an empty outcome")


if __name__ == "__main__":
    unittest.main()
