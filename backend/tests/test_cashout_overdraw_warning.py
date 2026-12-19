"""Paying out more cash than the drawer holds is recorded, and the person is told the figure it leaves.

Nothing refused a cash-out larger than the cash expected in the drawer, so the drawer could be driven to a negative
expected figure with no word said, and the shift then closed short with nobody able to say why. The pharmacy does
sometimes have to pay a real bill out of a thin drawer, so this stays a warning and never a block: the response
names the cash the drawer held before the payout and the shortfall, and the expense is still recorded.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_overdraw_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'overdraw.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CashOutOverdrawWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def _shift(self, opening_cash):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": opening_cash})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _cash_out(self, shift_id, amount, description="bill"):
        return self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h,
                           json={"category": "utilities", "description": description, "amount": amount,
                                 "reference_no": f"R-{description}"})

    def test_a_payout_larger_than_the_drawer_warns_and_is_still_recorded(self):
        shift_id = self._shift(100)
        r = self._cash_out(shift_id, 350)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("id", body, "the expense is recorded, not refused")
        warning = body.get("warning")
        self.assertIsNotNone(warning, f"the drawer held 100 and 350 left it: {body}")
        self.assertEqual(warning["expected_cash"], 100.0)
        self.assertEqual(warning["shortfall"], 250.0)
        self.assertFalse(warning["blocking"])
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).filter(Expense.shift_id == shift_id).count(), 1)
        finally:
            db.close()

    def test_a_payout_the_drawer_covers_says_nothing(self):
        shift_id = self._shift(500)
        r = self._cash_out(shift_id, 200)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("warning", r.json(), r.json())

    def test_the_warning_counts_the_earlier_payouts_too(self):
        shift_id = self._shift(500)
        first = self._cash_out(shift_id, 400, "first")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertNotIn("warning", first.json(), "500 held, 400 paid: still covered")
        second = self._cash_out(shift_id, 200, "second")
        self.assertEqual(second.status_code, 200, second.text)
        warning = second.json().get("warning")
        self.assertIsNotNone(warning, f"only 100 was left in the drawer: {second.json()}")
        self.assertEqual(warning["expected_cash"], 100.0)
        self.assertEqual(warning["shortfall"], 100.0)


if __name__ == "__main__":
    unittest.main()
