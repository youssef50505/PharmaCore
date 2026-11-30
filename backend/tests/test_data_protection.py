"""Data protection: sensitive staff actions leave a distinct audit trail, and no endpoint
shows salary or payroll figures to a non-owner role."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402

SENTINEL = "7777.13"
NON_OWNERS = {"cashier": "cash123", "pharmacist": "pharma123", "inventory": "inv123",
              "shift": "shift123", "delivery": "deliver123"}
# the salary as a standalone number (7777, 7777.0, 7777.13); digits inside barcodes, ids or timestamps do not count
SALARY_NUMBER = re.compile(r"(?<![\w.])7777(?:\.\d+)?(?![\w.]*\w)")
PAY_KEYS = re.compile(r"hourly_rate|total_pay|regular_pay|overtime_pay|payroll_monthly|monthly_payroll|salary_history|payroll_not_recorded", re.I)


class DataProtectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for u in db.query(User).all():
                u.salary = 7777.13
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _login(self, user, pw):
        sec.clear_failed_logins(f"login:{user}")
        r = self.c.post("/api/auth/login", json={"username": user, "password": pw})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _audit(self, action):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id.desc()).all()
        finally:
            db.close()

    def _uid(self, username):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.username == username).first().id
        finally:
            db.close()

    # ---- audit trail ----
    def test_salary_change_has_its_own_audit_entry(self):
        h = self._login("admin", "admin123")
        uid = self._uid("cashier")
        r = self.c.put(f"/api/users/{uid}", headers=h, json={"salary": 8100, "salary_reason": "raise"})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self._audit("USER_SALARY_CHANGED")
        self.assertTrue(rows, "salary edits need a distinct audit action")
        self.assertEqual(rows[0].severity, "warning")
        self.assertIn("7777.13", rows[0].details)
        self.assertIn("8100", rows[0].details)
        self.assertEqual(rows[0].username, "admin")

    def test_role_change_has_its_own_audit_entry(self):
        h = self._login("admin", "admin123")
        uid = self._uid("delivery")
        r = self.c.put(f"/api/users/{uid}", headers=h, json={"role": "assistant"})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self._audit("USER_ROLE_CHANGED")
        self.assertTrue(rows, "role changes need a distinct audit action")
        self.assertEqual(rows[0].severity, "warning")
        self.assertIn("delivery", rows[0].details)
        self.assertIn("assistant", rows[0].details)
        # and they show up in the staff group filter
        g = self.c.get("/api/security/audit-logs?group=staff", headers=h).json()
        self.assertIn("USER_ROLE_CHANGED", {x["action"] for x in g})

    def test_unchanged_salary_and_role_write_no_extra_entries(self):
        h = self._login("admin", "admin123")
        uid = self._uid("inventory")
        n_salary = len(self._audit("USER_SALARY_CHANGED"))
        n_role = len(self._audit("USER_ROLE_CHANGED"))
        r = self.c.put(f"/api/users/{uid}", headers=h, json={"salary": 7777.13, "role": "pharmacist"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self._audit("USER_SALARY_CHANGED")), n_salary)
        self.assertEqual(len(self._audit("USER_ROLE_CHANGED")), n_role)

    def test_password_reset_is_audited_as_warning(self):
        h = self._login("admin", "admin123")
        uid = self._uid("pharmacist")
        r = self.c.put(f"/api/users/{uid}", headers=h, json={"password": "BrandNew#123"})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self._audit("PASSWORD_RESET")
        self.assertTrue(rows)
        self.assertEqual(rows[0].severity, "warning")
        self.assertNotIn("BrandNew", rows[0].details)
        # restore the seed password so other tests keep working
        self.c.put(f"/api/users/{uid}", headers=h, json={"password": "pharma123"})

    # ---- salary / payroll exposure ----
    def test_no_get_endpoint_shows_pay_figures_to_non_owners(self):
        paths = [p for p, v in app.openapi()["paths"].items() if "get" in v and "{" not in p]
        self.assertGreater(len(paths), 30)
        uid = self._uid("cashier")
        paths += [f"/api/users/{uid}/salary-history"]
        for user, pw in NON_OWNERS.items():
            h = self._login(user, pw)
            for p in paths:
                if p == "/api/auth/login":
                    continue
                resp = self.c.get(p, headers=h)
                if resp.status_code != 200:
                    continue
                body = resp.text
                self.assertNotIn(SENTINEL, body, f"{user} sees a salary figure on {p}")
                self.assertIsNone(SALARY_NUMBER.search(body), f"{user} sees a salary figure on {p}")
                self.assertIsNone(PAY_KEYS.search(body), f"{user} sees pay fields on {p}: {PAY_KEYS.search(body).group(0) if PAY_KEYS.search(body) else ''}")

    def test_non_owners_cannot_use_pay_endpoints(self):
        uid = self._uid("cashier")
        for user, pw in NON_OWNERS.items():
            h = self._login(user, pw)
            self.assertEqual(self.c.get(f"/api/users/{uid}/salary-history", headers=h).status_code in (401, 403), True, user)
            self.assertIn(self.c.get("/api/payroll/payslips?month=2026-11", headers=h).status_code, (401, 403), user)
            self.assertIn(self.c.get("/api/advances", headers=h).status_code, (401, 403), user)
            self.assertIn(self.c.put("/api/payroll/bonus", headers=h, json={"user_id": uid, "month": "2026-11", "amount": 1}).status_code, (401, 403), user)
            r = self.c.put(f"/api/users/{uid}", headers=h, json={"salary": 1})
            self.assertIn(r.status_code, (401, 403), f"{user} edited a salary: {r.status_code} {r.text}")

    def test_shift_manager_attendance_report_has_no_pay_block(self):
        h = self._login("shift", "shift123")
        r = self.c.get("/api/attendance/report", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(PAY_KEYS.search(r.text))
        self.assertIsNone(SALARY_NUMBER.search(r.text))

    def test_user_list_masks_salary_for_non_owner(self):
        h = self._login("shift", "shift123")
        r = self.c.get("/api/users", headers=h)
        if r.status_code == 200:
            for u in r.json():
                self.assertFalse(u.get("salary"), "salary must be masked for non-owners")


if __name__ == "__main__":
    unittest.main()
