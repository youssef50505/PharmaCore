"""Cancelling a drawer-payment request: the requester or the owner, nobody else.

`cancel_cash_out_request` said "Only the person who asked or the owner can cancel it" and raised
`cash_out_cancel_forbidden`, but the guard was `can_see_expected_cash` - the capability an owner grants a shift
manager to see the expected cash before counting. That grant let its holder cancel somebody else's pending request.
The guard is `is_owner` now; the requester still cancels their own. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cocancel_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cocancel.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, CashOutRequest, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"),
          "granted": ("grantedmgr", "granted123")}


class CancelCashOutIsTheRequesterOrTheOwnersTests(unittest.TestCase):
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

    def test_a_granted_manager_cannot_cancel_someone_elses_request(self):
        rid = self._pending_request()
        r = self.call("granted", "DELETE", f"/api/cash-out-requests/{rid}")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "cash_out_cancel_forbidden", r.json())
        db = SessionLocal()
        try:
            req = db.query(CashOutRequest).filter(CashOutRequest.id == rid).first()
            self.assertEqual(req.status, "pending", "a refused cancel leaves the request waiting")
            self.assertIsNone(req.decided_by)
            self.assertEqual(db.query(AuditLog).filter(
                AuditLog.action == "SHIFT_CASH_OUT_REQUEST_CANCELLED").count(), 0)
        finally:
            db.close()

    def test_the_requester_still_cancels_their_own_request(self):
        rid = self._pending_request()
        r = self.call("shift_manager", "DELETE", f"/api/cash-out-requests/{rid}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        db = SessionLocal()
        try:
            req = db.query(CashOutRequest).filter(CashOutRequest.id == rid).first()
            self.assertEqual(req.status, "cancelled")
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_REQUEST_CANCELLED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the cancel is in the audit")
            self.assertEqual(audit.user_id, req.requested_by, "the audit names who cancelled it")
        finally:
            db.close()

    def test_the_owner_cancels_anyones_request_and_the_audit_names_them(self):
        rid = self._pending_request()
        r = self.call("admin", "DELETE", f"/api/cash-out-requests/{rid}")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            req = db.query(CashOutRequest).filter(CashOutRequest.id == rid).first()
            self.assertEqual(req.status, "cancelled")
            self.assertEqual(req.decided_by, 1)
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_REQUEST_CANCELLED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the cancel is in the audit")
            self.assertEqual(audit.user_id, 1, "the audit names the owner who cancelled it")
        finally:
            db.close()

    def test_the_refusal_and_its_arabic_name_owner_and_requester_only(self):
        detail = "Only the person who asked or the owner can cancel it."
        ar = translate_detail(detail)
        self.assertNotEqual(ar, detail, "the refusal has an Arabic detail")
        for who in ("المالك", "صاحب الطلب"):
            self.assertIn(who, ar, f"the Arabic names {who}: {ar}")
        self.assertNotIn("مدير", ar, f"the Arabic must not promise a granted manager: {ar}")


if __name__ == "__main__":
    unittest.main()
