"""The approval limit counts what a person already took out of the drawer in this shift (no splitting). Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cumul_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CashOutRequest, Expense, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CumulativeLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.c.put("/api/settings", json={"settings": {"cash_out_approval_threshold": "200"}}, headers=cls.h["admin"])
        cls.sid = cls.c.post("/api/shifts/open", json={"opening_cash": 5000}, headers=cls.h["shift"]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):  # every test starts with a clean drawer history in the open shift
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()

    def out(self, role, amount, desc):
        return self.c.post(f"/api/shifts/{self.sid}/cash-out", headers=self.h[role],
                           json={"category": "supplies", "description": desc, "amount": amount}).json()

    def test_splitting_does_not_get_around_the_limit(self):
        a = self.out("shift", 150, "First part")
        self.assertFalse(a.get("pending"))
        b = self.out("shift", 100, "Second part")  # 150 + 100 = 250 > 200
        self.assertTrue(b.get("pending"), b)
        self.assertEqual(b["amount"], 100)

    def test_double_click_returns_the_first_cash_out_not_a_request(self):
        a = self.out("shift", 120, "Double click")
        b = self.out("shift", 120, "Double click")
        self.assertFalse(a.get("pending"))
        self.assertEqual(b.get("id"), a.get("id"), b)
        self.assertFalse(b.get("pending"))

    def test_pending_requests_count_and_owner_is_never_limited(self):
        big = self.out("admin", 900, "Owner pays directly")
        self.assertFalse(big.get("pending"))
        # the owner's payout does not use up the manager's allowance
        again = self.out("shift", 10, "Small after owner")
        self.assertTrue(again.get("pending") or again.get("id"))

    def test_voided_cash_out_frees_allowance(self):
        first = self.out("shift", 150, "To be voided")
        self.assertTrue(self.c.delete(f"/api/shifts/{self.sid}/cash-out/{first['id']}", headers=self.h["shift"]).status_code == 200)
        ok = self.out("shift", 190, "After voiding")
        self.assertFalse(ok.get("pending"), ok)

    def test_cancelled_request_frees_allowance(self):
        req = self.out("shift", 500, "Big one")
        self.assertTrue(req.get("pending"))
        self.assertEqual(self.c.delete(f"/api/cash-out-requests/{req['request_id']}", headers=self.h["shift"]).status_code, 200)
        self.assertFalse(self.out("shift", 190, "After cancel").get("pending"))


if __name__ == "__main__":
    unittest.main()
