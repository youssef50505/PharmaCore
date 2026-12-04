"""Daily closing: a drawer variance the owner explained with a correction stops the day reading unbalanced.

The shift's own figures (expected, counted, difference) never move. The correction is a separate signed line,
so the day shows the raw variance exactly as the closer counted it, plus what is left unexplained.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dccorr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dccorr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

# one day per case so the cases never see each other's corrections
DAY_SHORT = "2020-03-10"      # short 50, never explained
DAY_COVERED = "2020-03-11"    # short 50, explained by a -50 correction
DAY_PARTIAL = "2020-03-12"    # short 50, only 20 of it explained


def at(day, h, m=0):
    y, mo, d = (int(x) for x in day.split("-"))
    return datetime(y, mo, d, h, m)


class DailyClosingCorrectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            cls.ids = {}
            for key, day in (("short", DAY_SHORT), ("covered", DAY_COVERED), ("partial", DAY_PARTIAL)):
                sh = Shift(branch_id=br.id, opened_by=admin.id, opened_at=at(day, 9), opening_cash=200,
                           closed_by=admin.id, closed_at=at(day, 17), expected_cash=300, counted_cash=250,
                           difference=-50, status="closed", difference_reason="drawer short")
                db.add(sh)
                db.flush()
                cls.ids[key] = sh.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def closing(self, day):
        r = self.c.get(f"/api/finance/daily-closing?day={day}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def correct(self, key, amount, reason="change handed to the bank"):
        r = self.c.post(f"/api/shifts/{self.ids[key]}/corrections", headers=self.h["admin"],
                        json={"correction_type": "drawer_short", "adjustment_amount": amount, "reason": reason})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_an_unexplained_short_drawer_keeps_the_day_unbalanced(self):
        rec = self.closing(DAY_SHORT)["reconciliation"]
        self.assertEqual((rec["expected_cash"], rec["counted_cash"], rec["variance"]), (300.0, 250.0, -50.0))
        self.assertEqual(rec["corrections"]["count"], 0)
        self.assertEqual((rec["corrections"]["net_adjustment"], rec["unexplained_variance"]), (0.0, -50.0))
        self.assertFalse(rec["balanced"])

    def test_a_correction_that_covers_the_variance_balances_the_day(self):
        self.correct("covered", -50.0)
        rec = self.closing(DAY_COVERED)["reconciliation"]
        self.assertEqual(rec["variance"], -50.0)  # the drawer figures are never rewritten
        self.assertEqual(rec["counted_cash"], 250.0)
        self.assertEqual(rec["corrections"]["count"], 1)
        self.assertEqual(rec["corrections"]["net_adjustment"], -50.0)
        self.assertEqual(rec["unexplained_variance"], 0.0)
        self.assertTrue(rec["balanced"])
        self.assertEqual(rec["corrections"]["shifts"], [{"shift_id": self.ids["covered"], "count": 1, "net_adjustment": -50.0}])
        # the other days are untouched by this correction
        self.assertEqual(self.closing(DAY_SHORT)["reconciliation"]["corrections"]["count"], 0)

    def test_a_partial_correction_leaves_the_rest_unexplained(self):
        self.correct("partial", -20.0, "part of it paid for cleaning")
        rec = self.closing(DAY_PARTIAL)["reconciliation"]
        self.assertEqual(rec["corrections"]["count"], 1)
        self.assertEqual(rec["corrections"]["net_adjustment"], -20.0)
        self.assertEqual(rec["unexplained_variance"], -30.0)
        self.assertFalse(rec["balanced"])


if __name__ == "__main__":
    unittest.main()
