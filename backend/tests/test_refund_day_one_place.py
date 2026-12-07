"""The refund-day rule lives in one place: a refund counts on the day the money went back.

"Which day does a refund belong to?" is answered by one query: the sale's first REFUND stock movement, falling back
to the sale day, and an invoice settled through returns booked per return on each return's own day instead of as one
whole refund. The rule used to be written by hand in seven places across six modules, and the copy in the owner's card
had lost the returns half of it: an invoice of 300 paid back as 150 yesterday and 150 today showed as one refund on
the sale day and nothing on the day the drawer paid out (fixed in #2175). The home is `app/shared/refund_days.py`
(#2179); five sites in four files still write it themselves, and issue #2176 carries them with a lane each.

This guard fails on a NEW copy and only warns when a known entry is gone: a guard that goes red when someone pays a
debt gets deleted a week later, and the deletion looks like housekeeping.
"""
import re
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The rule's two markers: it filters the sale's REFUND stock movements, and it takes the earliest one.
_REFUND_MOVEMENT = re.compile(r"reference_type\s*==\s*[\"']REFUND[\"']")
_FIRST_REFUND = re.compile(r"func\.min\(\s*StockMovement\.created_at\s*\)")

# Measured on main after #2175 and this slice: 3 sites in 2 files - reports_employee.py (busy under #2090) and
# accounting.py twice (the finance lane's handover, open as a draft). The owner's card, the customer books, the refunds
# report and finance/ledger.py read the home now. Issue #2176 carries what is left, with a lane each, and the warning
# below asks for an entry to be dropped as soon as its file stops writing the rule.
KNOWN_REFUND_DAY_COPIES = {
    "app/modules/analytics/owner_kpi_service.py",  # the owner's card, fixed in #2175
    "app/modules/analytics/reports_employee.py",  # busy under #2090
    "app/modules/finance/accounting.py",  # 2 sites: sale_effects and cashier_effects
}


def _refund_day_offenders(app_dir: Path) -> tuple[set, int]:
    """Files under `app/` that write the refund-day rule themselves, and how many files were read.

    The one home for the rule, `app/shared/refund_days.py`, is not an offender: it is where the rule belongs, and
    the pack guard treats `shared/pack_cost.py` the same way.
    """
    offenders, scanned = set(), 0
    for path in app_dir.rglob("*.py"):
        if path.parent.name == "shared" and path.name == "refund_days.py":
            continue  # the one home
        scanned += 1
        text = path.read_text(encoding="utf-8")
        if _REFUND_MOVEMENT.search(text) and _FIRST_REFUND.search(text):
            offenders.add(str(path.relative_to(app_dir.parent)))
    return offenders, scanned


def _guard_diff(found: set, known: set) -> tuple[set, set]:
    """(new sites that must fail the build, known entries that are gone and only need a warning)."""
    return found - known, known - found


class RefundDayOnePlaceTests(unittest.TestCase):
    def test_no_module_writes_the_refund_day_rule_itself(self):
        root = Path(__file__).resolve().parent.parent
        found, scanned = _refund_day_offenders(root / "app")
        # a scan that walked nothing would pass this test and prove nothing
        self.assertGreater(scanned, 100, f"the scan only saw {scanned} files")
        new, stale = _guard_diff(found, KNOWN_REFUND_DAY_COPIES)
        if stale:
            warnings.warn("the refund-day debt list has entries that are gone, remove them: "
                          + ", ".join(sorted(stale)), UserWarning, stacklevel=2)
        self.assertEqual(new, set(),
                         "these modules write the refund-day rule themselves; issue #2176 carries the one home")

    def test_the_guard_fails_on_a_new_copy_and_not_on_a_fixed_one(self):
        """The guard itself: a new site fails the build, a paid-off debt does not (issue #2176)."""
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app" / "modules"
            app.mkdir(parents=True)
            (app / "clean.py").write_text(
                "from app.modules.finance.accounting import sale_effects\n\n\ndef f(db):\n    return sale_effects(db)\n")

            found, scanned = _refund_day_offenders(Path(tmp) / "app")
            self.assertEqual((found, scanned), (set(), 1), "a clean tree has no offenders")

            # the home itself writes the rule, because that is where the rule lives: never an offender
            (Path(tmp) / "app" / "shared").mkdir()
            (Path(tmp) / "app" / "shared" / "refund_days.py").write_text(
                "from sqlalchemy import func\n\n\ndef first_refund(db, StockMovement):\n"
                "    return (db.query(StockMovement.reference_id, func.min(StockMovement.created_at))\n"
                "            .filter(StockMovement.reference_type == \"REFUND\")\n"
                "            .group_by(StockMovement.reference_id).subquery())\n")
            found, scanned = _refund_day_offenders(Path(tmp) / "app")
            self.assertEqual((found, scanned), (set(), 1), "the one home is not an offender and is not scanned")

            # a new copy: the rule written by hand again, the way all six sites write it
            (app / "fresh.py").write_text(
                "from sqlalchemy import func\n\n\ndef f(db, StockMovement):\n"
                "    first = (db.query(StockMovement.reference_id, func.min(StockMovement.created_at))\n"
                "             .filter(StockMovement.reference_type == \"REFUND\")\n"
                "             .group_by(StockMovement.reference_id).subquery())\n"
                "    return first\n")
            found, _ = _refund_day_offenders(Path(tmp) / "app")
            self.assertEqual(found, {"app/modules/fresh.py"})
            new, _stale = _guard_diff(found, set())
            self.assertEqual(new, {"app/modules/fresh.py"}, "a new copy fails the guard")

            # the same file with the copy paid off while the list still names it: warning, not a failure
            (app / "fresh.py").write_text(
                "from app.modules.finance.accounting import sale_effects\n\n\ndef f(db):\n    return sale_effects(db)\n")
            found, _ = _refund_day_offenders(Path(tmp) / "app")
            new, stale = _guard_diff(found, {"app/modules/fresh.py"})
            self.assertEqual(new, set(), "a paid-off debt does not fail the guard")
            self.assertEqual(stale, {"app/modules/fresh.py"}, "and it is reported so the list can be cleaned")


if __name__ == "__main__":
    unittest.main()
