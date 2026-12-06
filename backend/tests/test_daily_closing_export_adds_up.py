"""The exported day sheet adds up to its own Variance line when a drawer was counted and then opened again.

A reopened drawer keeps the count and the variance it was last closed at on its day row, but the day deliberately
leaves that variance out of its settled totals (`reopened_open`, `last_closed_*`). The export printed that unsettled
difference in the same amount column as the settled ones, so the shift lines summed to a figure the Variance line
never showed. Two drawers, no sales: 100 opened / 95 counted, and 100 opened / 90 counted then reopened.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exportaddsup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exportaddsup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.api.daily_closing import closing_export_rows  # noqa: E402


def _amount(cell: str) -> float:
    return float(cell) if cell not in ("", None) else 0.0


class DailyClosingExportAddsUpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _register(self, name: str) -> int:
        r = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _shift(self, register_id: int, opening: float, counted: float) -> int:
        opened = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                             json={"branch_id": 1, "opening_cash": opening, "register_id": register_id})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                             json={"counted_cash": counted, "difference_reason": "counted short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        return shift_id

    def test_the_shift_lines_add_up_to_the_variance_line_and_the_unsettled_count_is_named(self):
        first = self._shift(self._register("Adds Up A"), 100, 95)   # settled: -5.00
        second = self._shift(self._register("Adds Up B"), 100, 90)  # counted -10.00, then opened again
        reopened = self.c.post(f"/api/shifts/{second}/reopen", headers=self.h["admin"],
                               json={"reason": "the cashier counted the drawer again"})
        self.assertEqual(reopened.status_code, 200, reopened.text)

        day = self.c.get(f"/api/finance/daily-closing?date={clock.today().isoformat()}", headers=self.h["admin"])
        self.assertEqual(day.status_code, 200, day.text)
        d = day.json()
        rows = {r["id"]: r for r in d["shifts"]}
        self.assertIn(first, rows)
        self.assertIn(second, rows)
        self.assertTrue(rows[second]["reopened"], "the second drawer is open again")
        self.assertEqual(rows[second]["difference"], -10.0, "its last count and variance stay on the day row")
        self.assertEqual(d["reconciliation"]["variance"], -5.0, "the day settles only the drawer that stayed closed")

        sheet = closing_export_rows(d, False)
        shift_lines = [r for r in sheet if r[0].startswith("Shift #")]
        variance_line = next(r for r in sheet if r[0] == "Variance")
        # the seeded trading month leaves three closed drawers on today, so the sheet carries five shift lines; the
        # three seeded ones were counted at their expected cash and add nothing to the day's settled variance
        mine = {first, second}
        seeded_lines = [r for r in shift_lines if not any(r[0].startswith(f"Shift #{i} ") for i in mine)]
        self.assertEqual(len(seeded_lines), 3, f"the day also carries the three seeded drawers: {shift_lines}")
        for r in seeded_lines:
            self.assertEqual(_amount(r[1]), 0.0, f"a seeded drawer closed at its expected cash adds nothing: {r}")
        self.assertAlmostEqual(sum(_amount(r[1]) for r in shift_lines), _amount(variance_line[1]), places=2,
                               msg=f"the shift lines must add up to the Variance line: {shift_lines} vs {variance_line}")

        # paper is Arabic-Indic, data is data (#1627): the PDF rows and the xlsx rows carry the same figures in the two
        # forms, and the Arabic labels are identical in both, so only the shape of the number changes
        paper = closing_export_rows(d, True, paper=True)
        sheet_ar = closing_export_rows(d, True, paper=False)
        self.assertEqual(len(paper), len(sheet_ar))

        def latin(text: str) -> str:
            """The paper's figures read back as the spreadsheet's, so the two rows can be compared word for word."""
            return text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).replace("\u066b", ".").replace("\u066c", ",")

        checked = 0
        for p_row, s_row in zip(paper, sheet_ar):
            # a shift line carries its expected/counted figures inside the label, so only the shape of the number
            # differs between the two exports: the Arabic words are the same
            self.assertEqual(latin(p_row[0]), s_row[0], "the labels are the same Arabic in both exports")
            if s_row[1]:
                self.assertRegex(s_row[1], r"^-?\d+(\.\d+)?$", "the xlsx keeps numeric cells with the Latin point")
                self.assertFalse(any(ch in p_row[1] for ch in "0123456789"), "paper carries no Latin digit")
                self.assertIn("٫", p_row[1]) if "." in s_row[1] else None
                checked += 1
        self.assertGreater(checked, 3, "the day sheet has amounts to check")

        # the reopened drawer's -10.00 is stated, but as counted-not-settled, not as a settled difference
        second_line = next(r for r in sheet if r[0].startswith(f"Shift #{second} "))
        self.assertIn("counted 90.00", second_line[0])
        self.assertIn("open again", second_line[0])
        self.assertEqual(second_line[1], "", "an unsettled difference must not sit in the settled amount column")
        self.assertIn("not settled", second_line[2])
        self.assertIn("-10.00", second_line[2])

        unsettled = next((r for r in sheet if r[0].startswith("Counted but not settled")), None)
        self.assertIsNotNone(unsettled, f"the sheet names the counted-but-unsettled money: {[r[0] for r in sheet]}")
        self.assertEqual(unsettled[1], "-10.00")
        self.assertEqual(unsettled[2], "1")


if __name__ == "__main__":
    unittest.main()
