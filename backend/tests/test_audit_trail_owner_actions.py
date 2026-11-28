"""Every owner-area change leaves an audit row with who, branch, time and before/after."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_aud_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'aud.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AuditTrailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.admin_branch = db.query(User).filter(User.username == "admin").first().branch_id
        finally:
            db.close()
        cls.c = TestClient(app)
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/users", headers=cls.h, json={"username": "audemp", "password": "longenough1", "full_name_en": "Aud Emp", "full_name_ar": "موظف", "role": "pharmacist", "branch_id": 1, "salary": 4000})
        assert r.status_code in (200, 201), r.text
        cls.uid = r.json()["id"]

    def rows(self, action):
        db = SessionLocal()
        try:
            return [(l.username, l.branch_id, l.details, l.created_at, l.severity) for l in db.query(AuditLog).filter(AuditLog.action == action).all()]
        finally:
            db.close()

    def put(self, **kw):
        r = self.c.put(f"/api/users/{self.uid}", headers=self.h, json=kw)
        self.assertEqual(r.status_code, 200, r.text)

    def test_01_created_has_branch_and_salary(self):
        row = [r for r in self.rows("USER_CREATED") if "audemp" in r[2]][0]
        self.assertIn("branch 1", row[2])
        self.assertIn("4000", row[2])
        self.assertEqual(row[0], "admin")
        self.assertEqual(row[1], self.admin_branch)
        self.assertIsNotNone(row[3])

    def test_02_salary_and_role_before_after(self):
        self.put(salary=5000, role="assistant")
        sal = [r for r in self.rows("USER_SALARY_CHANGED") if "audemp" in r[2]][-1]
        self.assertIn("4000", sal[2]); self.assertIn("5000", sal[2]); self.assertEqual(sal[4], "warning")
        role = [r for r in self.rows("USER_ROLE_CHANGED") if "audemp" in r[2]][-1]
        self.assertIn("pharmacist -> assistant", role[2])

    def test_03_deactivate_reactivate_and_branch_move(self):
        self.put(is_active=False)
        d = [r for r in self.rows("USER_DEACTIVATED") if "audemp" in r[2]]
        self.assertEqual(len(d), 1); self.assertIn("True -> False", d[0][2])
        self.put(is_active=True)
        self.assertEqual(len([r for r in self.rows("USER_REACTIVATED") if "audemp" in r[2]]), 1)
        self.put(branch_id=2)
        m = [r for r in self.rows("USER_BRANCH_CHANGED") if "audemp" in r[2]][-1]
        self.assertIn("branch 1 -> 2", m[2])

    def test_04_no_row_when_nothing_changed(self):
        before = len(self.rows("USER_DEACTIVATED")) + len(self.rows("USER_ROLE_CHANGED"))
        self.put(is_active=True, role="assistant")
        self.assertEqual(before, len(self.rows("USER_DEACTIVATED")) + len(self.rows("USER_ROLE_CHANGED")))

    def test_05_permissions_before_after(self):
        r = self.c.put(f"/api/users/{self.uid}/permissions", headers=self.h, json={"allow": [], "deny": []})
        self.assertEqual(r.status_code, 200, r.text)
        rows = [x for x in self.rows("PERMISSIONS_UPDATED") if "audemp" in x[2]]
        self.assertIn("->", rows[-1][2])

    def test_06_branch_update_before_after_and_viewer(self):
        r = self.c.patch("/api/branches/2", headers=self.h, json={"phone": "0100-999"})
        self.assertEqual(r.status_code, 200, r.text)
        row = self.rows("BRANCH_UPDATED")[-1]
        self.assertIn("phone:", row[2]); self.assertIn("-> 0100-999", row[2])
        logs = self.c.get("/api/security/audit-logs?limit=250", headers=self.h).json()
        self.assertTrue(all("branch_id" in l for l in logs))
        mine = self.c.get(f"/api/security/audit-logs?branch_id={self.admin_branch}&action=USER_DEACTIVATED", headers=self.h).json()
        self.assertTrue(mine)
        csv = self.c.get("/api/security/audit-logs/export?fmt=csv", headers=self.h).text
        self.assertIn("Branch", csv.splitlines()[0])

    def test_07_shift_close_row(self):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json={"counted_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        row = self.rows("SHIFT_CLOSED")[-1]
        self.assertIn("Expected", row[2]); self.assertIn("counted", row[2]); self.assertEqual(row[0], "admin")


if __name__ == "__main__":
    unittest.main()
