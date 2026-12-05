"""Approving or rejecting a drawer payment is the owner's, not a grantable capability's.

`approve_cash_out` and `reject_cash_out` said "Only the owner approves/decides drawer payments" and raised
`cash_out_decide_forbidden`, but the guard they ran was `can_see_expected_cash` - the capability an owner grants a
shift manager so they can see the expected amount before counting. That grant also decided money leaving the drawer.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_coown_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'coown.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, CashOutRequest, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"),
          "granted": ("grantedmgr", "granted123")}


class CashOutDecisionIsTheOwnersTests(unittest.TestCase):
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
            db.add(User(username="grantedmgr", full_name_en="Granted Manager", full_name_ar="مدير بصلاحية",
                        password_hash=hash_password("granted123"), role="pharmacist", branch_id=branch_id,
                        is_active=True, perm_allow='["see_expected_cash"]'))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def _pending_request(self) -> int:
        self.assertEqual(self.call("admin", "PUT", "/api/settings",
                                   {"settings": {"cash_out_approval_threshold": "200"}}).status_code, 200)
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 1000}).json()["id"]
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "maintenance", "description": "AC repair", "amount": 500, "reference_no": "R-1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["pending"], r.json())
        return r.json()["request_id"]

    def test_the_grant_is_real(self):
        me = self.call("granted", "GET", "/api/auth/me")
        self.assertEqual(me.status_code, 200, me.text)
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_cannot_approve_or_reject_a_drawer_payment(self):
        rid = self._pending_request()
        for action, body in (("approve", None), ("reject", {"note": "not mine to decide"})):
            r = self.call("granted", "POST", f"/api/cash-out-requests/{rid}/{action}", body)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json().get("code"), "cash_out_decide_forbidden", r.json())
        db = SessionLocal()
        try:
            req = db.query(CashOutRequest).filter(CashOutRequest.id == rid).first()
            self.assertEqual(req.status, "pending", "a refused decision leaves the request waiting for the owner")
            self.assertIsNone(req.decided_by)
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action.in_(
                ["SHIFT_CASH_OUT_APPROVED", "SHIFT_CASH_OUT_REJECTED"])).count(), 0)
        finally:
            db.close()

    def test_the_owner_still_decides_and_the_audit_names_them(self):
        rid = self._pending_request()
        r = self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            req = db.query(CashOutRequest).filter(CashOutRequest.id == rid).first()
            self.assertEqual(req.status, "approved")
            self.assertEqual(req.decided_by, 1)
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_APPROVED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the approval is in the audit")
            self.assertEqual(audit.user_id, 1, "the audit names who approved it")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
