"""Audit gaps: user edits say what changed, password resets are distinct, attendance toggles are logged."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402


class AuditGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for k, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[k] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.cashier_id = cls.c.get("/api/auth/me", headers=cls.h["cashier"]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _logs(self, **params):
        r = self.c.get("/api/security/audit-logs", headers=self.h["admin"], params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_role_change_audit_names_old_and_new_role(self):
        # the seeded cashier account is an assistant now (cashier role was merged into it)
        r = self.c.put(f"/api/users/{self.cashier_id}", headers=self.h["admin"], json={"role": "pharmacist"})
        self.assertEqual(r.status_code, 200, r.text)
        logs = [l for l in self._logs(action="USER_UPDATED") if str(l.get("entity_id")) == str(self.cashier_id)]
        self.assertTrue(logs, "no USER_UPDATED audit row")
        self.assertIn("assistant", logs[0]["details"])
        self.assertIn("pharmacist", logs[0]["details"])
        # put it back for the other tests
        self.c.put(f"/api/users/{self.cashier_id}", headers=self.h["admin"], json={"role": "assistant"})

    def test_password_reset_is_a_distinct_audit_action(self):
        r = self.c.put(f"/api/users/{self.cashier_id}", headers=self.h["admin"], json={"password": "newpass123"})
        self.assertEqual(r.status_code, 200, r.text)
        logs = [l for l in self._logs(action="PASSWORD_RESET") if str(l.get("entity_id")) == str(self.cashier_id)]
        self.assertTrue(logs, "password reset was not logged as PASSWORD_RESET")
        self.assertIn("admin", logs[0]["username"])

    def test_attendance_toggle_is_audited(self):
        r1 = self.c.post("/api/attendance/toggle", headers=self.h["cashier"])
        if r1.status_code == 409:
            self.skipTest("shared-device mode manages attendance")
        actions = []
        for _ in range(2):
            r = self.c.post("/api/attendance/toggle", headers=self.h["cashier"])
            self.assertEqual(r.status_code, 200, r.text)
            actions.append(r.json()["action"])
        for act in actions:
            logs = [l for l in self._logs(action=f"ATTENDANCE_{act.upper()}") if str(l.get("entity_id")) == str(self.cashier_id)]
            self.assertTrue(logs, f"{act} not audited")

    def test_attendance_group_filter(self):
        r = self.c.post("/api/attendance/toggle", headers=self.h["cashier"])
        if r.status_code == 409:
            self.skipTest("shared-device mode manages attendance")
        grouped = self._logs(group="attendance")
        self.assertTrue(grouped, "attendance audit group is empty")
        self.assertTrue(all(l["action"].startswith("ATTENDANCE_") for l in grouped))


if __name__ == "__main__":
    unittest.main()
