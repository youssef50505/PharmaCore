"""The owner can never be both the person who asks for drawer cash and the person who approves it (#1868).

`approve_cash_out` checks one thing: the caller is the owner. It does not compare the approver with the requester,
because it does not have to: a `CashOutRequest` is only written inside the branch of `shift_cash_out` that excludes the
owner (`limit > 0 and not is_owner(...)`), so the owner's own payout becomes an `Expense` directly and there is no
request to approve. The separation of duties is therefore real but *emergent*: it comes out of a compound condition,
not out of a written rule, and it would fall silently if someone later let the owner file a request or raised the limit
over them.

This test pins the invariant, and the comment in `cash_out.py` tells the next reader that the approval gate leans on it.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_coowner_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'coowner.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, CashOutRequest, Expense, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("cashierph", "pharma123")}


class TheOwnerNeverFilesACashOutRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            branch_id = db.query(Branch).first().id
            db.add(User(username="cashierph", full_name_en="Duty Pharmacist", full_name_ar="صيدلي المناوبة",
                        password_hash=hash_password("pharma123"), role="pharmacist", branch_id=branch_id,
                        is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "200"}}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def _shift(self, role):
        r = self.c.post("/api/shifts/open", headers=self.h[role], json={"opening_cash": 5000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _cash_out(self, role, shift_id, amount, description):
        return self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h[role],
                           json={"category": "maintenance", "description": description, "amount": amount,
                                 "reference_no": f"R-{description}"})

    def test_the_owner_never_files_a_request_even_far_above_the_limit(self):
        shift_id = self._shift("admin")
        r = self._cash_out("admin", shift_id, 900, "owner payout above the limit")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("pending", r.json(), f"the owner's payout is recorded, not queued: {r.json()}")
        db = SessionLocal()
        try:
            filed = db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift_id).count()
        finally:
            db.close()
        self.assertEqual(filed, 0, "an owner's payout must never become a request, or they could approve their own")

    def test_a_non_owner_above_the_limit_does_file_one(self):
        shift_id = self._shift("pharmacist")
        r = self._cash_out("pharmacist", shift_id, 900, "pharmacist payout above the limit")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), f"above the limit the payout waits for the owner: {r.json()}")
        self.assertIsNotNone(r.json().get("request_id"))
        self._request_id = r.json()["request_id"]

    def test_the_owner_decides_the_request_a_non_owner_filed(self):
        shift_id = self._shift("pharmacist")
        filed = self._cash_out("pharmacist", shift_id, 900, "waiting for the owner")
        self.assertTrue(filed.json().get("pending"), filed.json())
        request_id = filed.json()["request_id"]
        approve = self.c.post(f"/api/cash-out-requests/{request_id}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 200, approve.text)
        me = self.c.get("/api/auth/me", headers=self.h["pharmacist"])
        self.assertEqual(me.status_code, 200, me.text)


if __name__ == "__main__":
    unittest.main()
