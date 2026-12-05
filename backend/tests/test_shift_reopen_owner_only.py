"""Reopening a closed drawer is the owner's, not a grantable capability's.

`reopen_shift` promised "only the owner can reopen" and raised `shift_owner_only`, but the guard it ran was
`can_see_expected_cash`, which the owner hands out so a shift manager can see the expected amount before counting.
That also handed over the power to unlock a drawer somebody else counted and closed, void the live count and take the
day out of balance. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopenown_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopenown.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Register, Shift, ShiftHandover, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

REASON = "the second cashier recounted the drawer"


class ReopenIsTheOwnersTests(unittest.TestCase):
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
            for model in (ShiftHandover, ShiftMember, Shift, Register):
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

    def test_a_granted_manager_cannot_reopen_someone_elses_drawer(self):
        shift_id = self._closed_shift()
        r = self.call("granted", "POST", f"/api/shifts/{shift_id}/reopen", {"reason": REASON})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "shift_owner_only", r.json())
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            self.assertEqual(shift.status, "closed", "a refused reopen leaves the drawer closed")
            self.assertIsNotNone(shift.counted_cash, "and keeps the count the cashier recorded")
            reopened = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED",
                                                  AuditLog.entity_id == str(shift_id)).count())
            self.assertEqual(reopened, 0, "a refused reopen writes no reopen entry")
        finally:
            db.close()

    def test_the_owner_still_reopens_and_the_audit_names_them_and_the_reason(self):
        shift_id = self._closed_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/reopen", {"reason": REASON})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "open")
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            self.assertEqual(shift.status, "open")
            self.assertEqual(shift.reopen_reason, REASON)
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED", AuditLog.entity_id == str(shift_id))
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the reopen is in the audit")
            self.assertEqual(audit.user_id, 1, "the audit names who reopened it")
            self.assertIn(REASON, audit.details, "and why")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
