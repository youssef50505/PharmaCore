"""The ledger restore drill (scripts/restore_drill_ledger.py) passes on a clean restore and FAILS when the restored copy is
altered by one pound: a drill that cannot fail proves nothing. It runs in its own process and its own temp database."""
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SCRIPT = BACKEND / "scripts" / "restore_drill_ledger.py"


def run(*flags):
    return subprocess.run([sys.executable, str(SCRIPT), *flags], cwd=BACKEND, capture_output=True, text=True, timeout=180)


class LedgerRestoreDrillTests(unittest.TestCase):
    def test_clean_restore_is_identical(self):
        p = run()
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-1500:])
        self.assertIn("RESULT: IDENTICAL", p.stdout)
        self.assertIn("integrity_check: ok | ok", p.stdout)

    def test_a_changed_copy_is_caught(self):
        p = run("--tamper")
        self.assertEqual(p.returncode, 1, p.stdout[-1500:] + p.stderr[-1500:])
        self.assertIn("RESULT: MISMATCH", p.stdout)
        self.assertIn("sales_total", p.stdout)


if __name__ == "__main__":
    unittest.main()
