"""Voiding a recorded drawer payment: the recorder or the owner, and an approved payout only the owner.

`shift_cash_out_void` promised "Only the person who recorded it or the owner can cancel it." but ran
`can_see_expected_cash` - the grantable capability an owner hands a shift manager. So a grant holder who never
recorded the payment could void it, and (second check) could also void a payout the owner had approved, whose own
refusal said "Only the owner can cancel it." Both guards now follow the message. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_covoid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'covoid.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, CashOutRequest, Expense, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "recorder": ("shift", "shift123"),
          "granted": ("grantedmgr", "granted123")}


class CashOutVoidIsTheRecordersOrTheOwnersTests(unittest.TestCase):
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
        cls.uid = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            me = cls.c.get("/api/auth/me", headers=cls.h[role])
            assert me.status_code == 200, f"me of {u} failed: {me.status_code} {me.text}"
            cls.uid[role] = me.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()  # SQLite reuses a freed shift id, and the till's dedupe matches on it
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.call("admin", "PUT", "/api/settings",
                                   {"settings": {"cash_out_approval_threshold": "200"}}).status_code, 200)
        self.shift_id = self.call("recorder", "POST", "/api/shifts/open", {"opening_cash": 1000}).json()["id"]

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def _recorded_payment(self, amount=50) -> int:
        r = self.call("recorder", "POST", f"/api/shifts/{self.shift_id}/cash-out",
                      {"category": "maintenance", "description": "AC repair", "amount": amount, "reference_no": "R-1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("pending", r.json(), r.json())
        return r.json()["id"]

    def test_the_grant_is_real(self):
        me = self.call("granted", "GET", "/api/auth/me")
        self.assertEqual(me.status_code, 200, me.text)
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_cannot_void_someone_elses_payment(self):
        expense_id = self._recorded_payment()
        r = self.call("granted", "DELETE", f"/api/shifts/{self.shift_id}/cash-out/{expense_id}")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "cash_out_cancel_forbidden", r.json())
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(Expense).filter(Expense.id == expense_id).first(),
                                 "a refused void leaves the payment in the drawer")
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_VOIDED").count(), 0)
        finally:
            db.close()

    def test_the_recorder_still_voids_their_own_payment(self):
        expense_id = self._recorded_payment()
        r = self.call("recorder", "DELETE", f"/api/shifts/{self.shift_id}/cash-out/{expense_id}")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertIsNone(db.query(Expense).filter(Expense.id == expense_id).first())
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_VOIDED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the void is in the audit")
            self.assertEqual(audit.user_id, self.uid["recorder"], "the audit names the person who recorded it")
        finally:
            db.close()

    def test_the_owner_voids_anyones_payment_and_the_audit_names_them(self):
        expense_id = self._recorded_payment()
        r = self.call("admin", "DELETE", f"/api/shifts/{self.shift_id}/cash-out/{expense_id}")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertIsNone(db.query(Expense).filter(Expense.id == expense_id).first())
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CASH_OUT_VOIDED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertEqual(audit.user_id, self.uid["admin"], "the audit names the owner")
        finally:
            db.close()

    def test_an_owner_approved_payout_is_only_the_owners_to_cancel(self):
        r = self.call("recorder", "POST", f"/api/shifts/{self.shift_id}/cash-out",
                      {"category": "maintenance", "description": "AC repair", "amount": 500, "reference_no": "R-2"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["pending"], r.json())
        request_id = r.json()["request_id"]
        approved = self.call("admin", "POST", f"/api/cash-out-requests/{request_id}/approve")
        self.assertEqual(approved.status_code, 200, approved.text)
        expense_id = approved.json()["expense_id"]

        refused = self.call("recorder", "DELETE", f"/api/shifts/{self.shift_id}/cash-out/{expense_id}")
        self.assertEqual(refused.status_code, 403, refused.text)
        detail = refused.json()["detail"]
        self.assertIn("owner", detail, f"the refusal names the owner: {detail}")
        self.assertNotEqual(translate_detail(detail), detail, "the refusal has an Arabic detail")

        cancelled = self.call("admin", "DELETE", f"/api/shifts/{self.shift_id}/cash-out/{expense_id}")
        self.assertEqual(cancelled.status_code, 200, cancelled.text)

    def test_the_recorders_refusal_and_its_arabic_name_recorder_and_owner(self):
        detail = "Only the person who recorded it or the owner can cancel it."
        ar = translate_detail(detail)
        self.assertNotEqual(ar, detail, "the refusal has an Arabic detail")
        for who in ("اللي سجله", "المالك"):
            self.assertIn(who, ar, f"the Arabic names {who}: {ar}")


if __name__ == "__main__":
    unittest.main()
