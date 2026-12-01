"""The per-day cash-out approval limit on PUT /api/finance/expenses/{id} must be checked against the day the
expense actually stays on. When the edit omits expense_date the expense keeps its old date, but the limit used
to be checked against today, falsely refusing edits on days whose own total is under the limit. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finthrdate_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ftd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceExpenseThresholdDateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(User).filter(User.username == "shift").first().branch_id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.c.put("/api/settings", json={"settings": {"cash_out_approval_threshold": "200"}}, headers=cls.h["admin"])
        db = SessionLocal()
        try:
            uid = db.query(User).filter(User.username == "shift").first().id
        finally:
            db.close()
        r = cls.c.put(f"/api/users/{uid}/permissions", json={"allow": ["finance"], "deny": []}, headers=cls.h["admin"])
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()

    def post(self, amount, desc, day=None):
        body = {"branch_id": self.branch, "category": "other", "description": desc,
                "amount": amount, "payment_method": "cash"}
        if day:
            body["expense_date"] = day
        return self.c.post("/api/finance/expenses", headers=self.h["shift"], json=body)

    def test_edit_without_date_is_limited_against_the_expenses_own_day(self):
        old_day = (date.today() - timedelta(days=5)).isoformat()
        eid = self.post(150, "old", day=old_day).json()["id"]
        self.assertEqual(self.post(150, "today").status_code, 200)  # today now holds 150 of the 200 limit
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h["shift"], json={
            "branch_id": self.branch, "category": "other", "description": "old", "amount": 120, "payment_method": "cash"})
        # The expense stays on the old day, whose total becomes 120: under the limit, so the edit must pass.
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(Expense, eid).amount, 120)
        finally:
            db.close()

    def test_edit_with_explicit_date_is_limited_against_that_day(self):
        old_day = (date.today() - timedelta(days=5)).isoformat()
        eid = self.post(150, "old", day=old_day).json()["id"]
        self.assertEqual(self.post(150, "today").status_code, 200)
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h["shift"], json={
            "branch_id": self.branch, "category": "other", "description": "old", "amount": 120,
            "payment_method": "cash", "expense_date": old_day})
        self.assertEqual(r.status_code, 200, r.text)  # control: an explicit date already checks the right day

    def test_edit_without_date_still_refused_when_its_own_day_exceeds(self):
        eid = self.post(150, "a").json()["id"]
        self.assertEqual(self.post(100, "b").status_code, 403)  # today is full at the limit
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h["shift"], json={
            "branch_id": self.branch, "category": "other", "description": "a", "amount": 250, "payment_method": "cash"})
        self.assertEqual(r.status_code, 403, r.text)  # today really is over the limit: the refusal must stay


if __name__ == "__main__":
    unittest.main()
