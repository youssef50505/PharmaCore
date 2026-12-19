"""A money figure the server never sent must not print as 0.00 (tools/qc/money_zero_guard.py).

`money(x ?? 0)` prints a zero for a field that never arrived, and nothing on the screen tells the reader it was
missing. The guard scans the frontend for that shape and passes only when every line either has no coercion or says
`counted-absent` on the same line. The debt list holds what exists today, so the repository is green and a NEW line
fails.

These tests are the guard's own proof, in both directions: a synthetic source with `money(x ?? 0)` must be caught, and
the same source with the marker must pass. Without that pair the guard is a file that always says OK.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.qc.money_zero_guard import DEBT, report, scan  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "frontend" / "src"


class NoFabricatedMoneyZero(unittest.TestCase):
    def test_the_repository_has_no_new_coerced_zero(self):
        """The frontend as it stands: nothing new, and the debt list is neither lying nor growing."""
        self.assertTrue(FRONTEND.is_dir(), f"the frontend sources are not here: {FRONTEND}")
        result = report(str(FRONTEND))
        self.assertEqual(result["new"], [], "a money call coerces a missing value to zero without the "
                                           "counted-absent marker - print nothing, or say why the zero is real")
        self.assertEqual(result["stale"], [], "a DEBT entry no longer matches the source: remove it")

    def test_a_coerced_zero_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Screen.tsx").write_text("const a = money(row.due ?? 0);\n", encoding="utf-8")
            result = report(tmp, debt={})
        self.assertEqual(len(result["new"]), 1)
        self.assertEqual(result["new"][0]["arg"], "row.due ?? 0")
        self.assertEqual(result["new"][0]["line"], 1)

    def test_the_marker_excuses_a_deliberate_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Screen.tsx").write_text(
                "const a = money(row.due ?? 0); // counted-absent: the endpoint always sends due, 0 means nothing owed\n",
                encoding="utf-8")
            self.assertEqual(report(tmp, debt={})["new"], [])

    def test_a_second_copy_in_the_same_file_is_a_new_line(self):
        """The debt is counted, not a set: the same coercion twice is twice the debt, and the second copy fails."""
        key = next(iter(DEBT))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Screen.tsx").write_text(
                f"const a = {key[1]}({key[2]});\nconst b = {key[1]}({key[2]});\n", encoding="utf-8")
            result = report(tmp, debt={key: 1})
        self.assertEqual(len(result["new"]), 1)
        self.assertEqual(result["new"][0]["count"], 2)

    def test_a_paid_debt_only_warns(self):
        """Paying the debt must not turn the guard red, or the guard gets deleted."""
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Screen.tsx").write_text("const a = money(row.due);\n", encoding="utf-8")
            result = report(tmp, debt={("Screen.tsx", "money", "row.due ?? 0"): 1})
        self.assertEqual(result["new"], [])
        self.assertEqual(result["stale"], [("Screen.tsx", "money", "row.due ?? 0")])

    def test_a_test_file_is_not_the_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Screen.test.tsx").write_text("const a = money(row.due ?? 0);\n", encoding="utf-8")
            self.assertEqual(scan(tmp), [])


if __name__ == "__main__":
    unittest.main()
