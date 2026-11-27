"""Staff with the finance capability cannot skip the cash-out approval limit through /api/finance/expenses. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finthr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ft.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CashOutRequest, Expense, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceExpenseThresholdTests(unittest.TestCase):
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

    def post(self, who, amount, method="cash", desc="x"):
        return self.c.post("/api/finance/expenses", headers=self.h[who], json={
            "branch_id": self.branch, "category": "other", "description": desc, "amount": amount, "payment_method": method})

    def test_staff_cash_above_limit_is_refused(self):
        r = self.post("shift", 500)
        self.assertEqual(r.status_code, 403, r.text)

    def test_staff_cash_under_limit_ok_but_not_split(self):
        self.assertEqual(self.post("shift", 150, desc="a").status_code, 200)
        self.assertEqual(self.post("shift", 100, desc="b").status_code, 403)

    def test_staff_non_cash_and_owner_unlimited(self):
        self.assertEqual(self.post("shift", 5000, method="bank_transfer").status_code, 200)
        self.assertEqual(self.post("admin", 5000).status_code, 200)

    def test_edit_cannot_push_over_limit(self):
        eid = self.post("shift", 100).json()["id"]
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h["shift"], json={
            "branch_id": self.branch, "category": "other", "description": "x", "amount": 900, "payment_method": "cash"})
        self.assertEqual(r.status_code, 403, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(Expense, eid).amount, 100)
        finally:
            db.close()

    def _approved_request(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        sid = self.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=self.h["shift"]).json()["id"]
        big = self.c.post(f"/api/shifts/{sid}/cash-out", headers=self.h["shift"],
                          json={"category": "maintenance", "description": "AC repair", "amount": 500, "reference_no": "R-1"}).json()
        self.assertTrue(big.get("pending"), big)
        ok = self.c.post(f"/api/cash-out-requests/{big['request_id']}/approve", headers=self.h["admin"])
        self.assertEqual(ok.status_code, 200, ok.text)
        return sid, big["request_id"], ok.json()["expense_id"]

    def _request_expense_id(self, rid):
        db = SessionLocal()
        try:
            return db.get(CashOutRequest, rid).expense_id
        finally:
            db.close()

    def test_voiding_an_approved_cash_out_clears_the_request_link(self):
        sid, rid, eid = self._approved_request()
        self.assertEqual(self._request_expense_id(rid), eid)
        r = self.c.delete(f"/api/shifts/{sid}/cash-out/{eid}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(self._request_expense_id(rid))

    def test_deleting_the_expense_clears_the_request_link(self):
        sid, rid, eid = self._approved_request()
        r = self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(self._request_expense_id(rid))


if __name__ == "__main__":
    unittest.main()
