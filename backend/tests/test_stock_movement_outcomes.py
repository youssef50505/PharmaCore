"""Every stock movement type in the code has a declared outcome in the books.

The gap #2299 found was not a missing line: it was a movement type nobody had decided about. A batch typed onto the
shelf posted `purchase` with no purchase order, which the receipt entries skip (they need a PO) and the stock
adjustments skip (they only listed `adjustment_in`), so the shelf grew and the inventory account did not.

A guard that only reads the quoted strings would wave through the one place a type comes from a request body
(`movement_type=payload.movement_type` on the adjustment screen): the count would say "every type is covered" while a
type it never looked at was live. So this test reads every `movement_type=` assignment in `app/`, and each one must be
either a quoted literal declared in `ledger.MOVEMENT_LEDGER_OUTCOME`, or a named dynamic source whose accepted values
are themselves proven below. A new assignment of any other shape fails with its file and line.
"""
import re
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.modules.finance.ledger import MOVEMENT_LEDGER_OUTCOME  # noqa: E402

ASSIGNMENT = re.compile(r'movement_type\s*=(?!=)\s*([^,\n)]+)')
LITERAL = re.compile(r'^"[a-z_]+"$')
# Every assignment whose value is not a single quoted literal is declared here with the values it can produce, so
# nothing reaches the shelf under a type this test never looked at. Two today: the adjustment screen takes the type
# from the request body (the service refuses anything outside that set with 400 movement_type_invalid), and the expiry
# screen picks between a disposal and a return from its `action` query parameter.
DYNAMIC_SOURCES = {
    # the three it dispatches on, plus `return_supplier`, which it names only to refuse it (400 use_supplier_return):
    # every type that screen can reach is in the table, whether it writes it or turns it away
    "payload.movement_type": {"adjustment_in", "adjustment_out", "damage", "return_supplier"},
    '"disposal" if action == "dispose" else "return_supplier"': {"disposal", "return_supplier"},
}


def assignments() -> list:
    """(path, line number, right-hand side) for every movement_type assignment in app/."""
    found = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "Column(" in line:
                continue  # the model's own column definition, not a movement being written
            m = ASSIGNMENT.search(line)
            if m:
                found.append((path.relative_to(BACKEND), n, m.group(1).strip()))
    return found


class StockMovementOutcomes(unittest.TestCase):
    def test_every_assignment_is_a_declared_literal_or_a_declared_dynamic_source(self):
        rows = assignments()
        self.assertTrue(rows, "the scan found no movement_type assignment at all: the pattern or the path is wrong")
        undeclared = [(str(p), n, rhs) for p, n, rhs in rows
                      if not LITERAL.match(rhs) and rhs not in DYNAMIC_SOURCES]
        self.assertEqual([], undeclared,
                         "a movement type is built from something this test cannot resolve; declare it in "
                         f"DYNAMIC_SOURCES and prove its accepted values: {undeclared}")

    def test_every_literal_type_has_a_declared_outcome(self):
        literals = {rhs.strip('"') for _, _, rhs in assignments() if LITERAL.match(rhs)}
        self.assertTrue(literals, "no literal movement types found: the scan is broken")
        self.assertEqual([], sorted(literals - set(MOVEMENT_LEDGER_OUTCOME)),
                         "a stock movement type with no decided outcome in the books")

    def test_every_declared_dynamic_source_produces_declared_types(self):
        for source, values in DYNAMIC_SOURCES.items():
            self.assertEqual(set(), values - set(MOVEMENT_LEDGER_OUTCOME),
                             f"{source} can produce a type the ledger has no outcome for")

    def test_the_adjustment_screen_accepts_only_declared_types(self):
        """The dynamic source's accepted values are read off the service, not assumed."""
        source = (BACKEND / "app/modules/inventory/stock_service.py").read_text(encoding="utf-8")
        accepted = set(re.findall(r'payload\.movement_type == "([a-z_]+)"', source))
        for group in re.findall(r'payload\.movement_type in \(([^)]*)\)', source):
            accepted |= set(re.findall(r'"([a-z_]+)"', group))
        self.assertTrue(accepted, "no accepted movement types found on the adjustment screen")
        self.assertEqual(DYNAMIC_SOURCES["payload.movement_type"], accepted,
                         "the screen's accepted set changed: the declared dynamic source is stale")
        self.assertEqual(set(), accepted - set(MOVEMENT_LEDGER_OUTCOME),
                         "the screen accepts a type the ledger has no outcome for")
        # and it refuses everything else, which is what bounds the set the test just proved
        self.assertIn('"movement_type_invalid"', source)

    def test_no_outcome_is_left_empty(self):
        for kind, outcome in MOVEMENT_LEDGER_OUTCOME.items():
            self.assertTrue(outcome.strip(), f"{kind} has an empty outcome")


if __name__ == "__main__":
    unittest.main()
