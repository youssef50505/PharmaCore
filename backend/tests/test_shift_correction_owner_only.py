"""Recording a correction on a closed shift is the owner's, not a grantable capability's.

`add_shift_correction` is documented "Owner only" and raised `shift_owner_only`, but the guard it ran was
`can_see_expected_cash` - the capability an owner grants a shift manager so they can see the expected amount before
counting. That also let them write a correction into a closed shift's books, which changes what the day says without
touching the drawer. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_corrown_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'corrown.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

REASON = "the second cashier recounted the drawer"


class CorrectionIsTheOwnersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).first().id
            granted = User(username="grantedmgr", full_name_en="Granted Manager", full_name_ar="مدير بصلاحية",
                           password_hash=hash_password("granted123"), role="pharmacist",
                           branch_id=cls.branch_id, is_active=True, perm_allow='["see_expected_cash"]')
            db.add(granted)
            db.commit()
            cls.granted_id = granted.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for key, (user, password) in {"admin": ("admin", "admin123"), "granted": ("grantedmgr", "granted123"),
                                      "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, f"login of {user} failed: {r.status_code} {r.text}"
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for model in (ShiftCorrection, ShiftHandover, ShiftMember, Shift, Register):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def _closed_shift(self) -> int:
        r = self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        r = self.call("cashier", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def test_the_grant_is_real(self):
        me = self.call("granted", "GET", "/api/auth/me")
        self.assertEqual(me.status_code, 200, me.text)
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_cannot_correct_a_closed_shift(self):
        shift_id = self._closed_shift()
        r = self.call("granted", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -10, "reason": "should not land"})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "shift_owner_only", r.json())
        db = SessionLocal()
        try:
            self.assertEqual(db.query(ShiftCorrection).filter(ShiftCorrection.shift_id == shift_id).count(), 0,
                             "a refused correction writes nothing")
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CORRECTION_ADDED",
                                               AuditLog.entity_id == str(shift_id)).count())
            self.assertEqual(audit, 0, "and no audit entry")
        finally:
            db.close()

    def test_the_owner_still_records_a_correction_and_the_audit_names_them(self):
        shift_id = self._closed_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -10, "reason": "coins short at the bank"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.query(ShiftCorrection).filter(ShiftCorrection.shift_id == shift_id).first()
            self.assertIsNotNone(row, "the correction is recorded")
            self.assertEqual(row.created_by, 1)
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CORRECTION_ADDED",
                                               AuditLog.entity_id == str(shift_id)).order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the correction is in the audit")
            self.assertEqual(audit.user_id, 1, "the audit names who recorded it")
            self.assertIn("coins short at the bank", audit.details, "and why")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
