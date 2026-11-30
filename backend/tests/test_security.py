"""Security: JWT secret, login throttle, branch isolation, password change, real-start seed."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sec.db').as_posix()}"
os.environ.pop("PHARMACORE_SECRET_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(client, u, p):
    return client.post("/api/auth/login", json={"username": u, "password": p})


class SecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def auth(self, u, p):
        r = login(self.client, u, p)
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]

    def test_secret_key_is_not_the_old_hardcoded_value(self):
        self.assertNotIn("change-in-prod", sec.SECRET_KEY)
        self.assertGreaterEqual(len(sec.SECRET_KEY), 32)

    def test_throttle_is_a_growing_wait_not_a_lockout(self):
        key = "login:unit-test-user"
        sec.clear_failed_logins(key)
        for _ in range(4):
            sec.record_failed_login(key)
        sec.check_login_rate_limit(key)  # 4 wrong tries: no delay at all
        sec.record_failed_login(key)  # 5th wrong try: now the wait starts
        with self.assertRaises(Exception) as ctx:
            sec.check_login_rate_limit(key)
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("Retry-After", ctx.exception.headers)
        self.assertLessEqual(int(ctx.exception.headers["Retry-After"]), 15)
        self.assertEqual(sec._delay_for(40), 300)  # never more than 5 minutes
        # the wait ends by itself
        real = sec.time.time()
        with mock.patch.object(sec.time, "time", return_value=real + 20):
            sec.check_login_rate_limit(key)
        sec.clear_failed_logins(key)
        sec.check_login_rate_limit(key)

    def test_wrong_password_flow_over_http(self):
        for _ in range(5):
            self.assertEqual(login(self.client, "inventory", "nope").status_code, 401)
        r = login(self.client, "inventory", "inv123")
        self.assertEqual(r.status_code, 429)  # waiting, even with the right password
        self.assertIn("seconds", r.json()["detail"])
        sec.clear_failed_logins("login:inventory")

    def test_branch_isolation(self):
        h, me = self.auth("cashier", "cash123")
        own = me["branch_id"]
        db = SessionLocal()
        other = db.query(Branch).filter(Branch.id != own).first().id
        db.close()
        # asking for another branch is refused
        self.assertEqual(self.client.get(f"/api/inventory/overview?branch_id={other}", headers=h).status_code, 403)
        self.assertEqual(self.client.get(f"/api/dashboard/summary?branch_id={other}", headers=h).status_code, 403)
        body = {"branch_id": other, "items": [{"medicine_id": 1, "quantity": 1, "unit": "box"}], "payment_method": "cash", "amount_paid": 999999}
        self.assertEqual(self.client.post("/api/sales", json=body, headers=h).status_code, 403)
        # no branch given: narrowed to his own branch, not "all branches"
        r = self.client.get("/api/branches", headers=h)
        self.assertEqual([b["id"] for b in r.json()], [own])
        # admin still sees all
        ha, _ = self.auth("admin", "admin123")
        self.assertGreater(len(self.client.get("/api/branches", headers=ha).json()), 1)
        self.assertEqual(self.client.get(f"/api/dashboard/summary?branch_id={other}", headers=ha).status_code, 200)

    def test_dashboard_without_branch_is_own_branch_for_staff(self):
        # the shift manager only sees sales from his own shifts, so never more than the branch total
        h, me = self.auth("shift", "shift123")
        ha, _ = self.auth("admin", "admin123")
        staff = self.client.get("/api/dashboard/summary", headers=h).json()["kpis"]["total_sales_today"]
        own = self.client.get(f"/api/dashboard/summary?branch_id={me['branch_id']}", headers=ha).json()["kpis"]["total_sales_today"]
        self.assertLessEqual(staff, own)

    def test_change_password(self):
        h, _ = self.auth("pharmacist", "pharma123")
        url = "/api/auth/change-password"
        self.assertEqual(self.client.post(url, json={"current_password": "wrong", "new_password": "newpass99"}, headers=h).status_code, 400)
        self.assertEqual(self.client.post(url, json={"current_password": "pharma123", "new_password": "short"}, headers=h).status_code, 422)
        self.assertEqual(self.client.post(url, json={"current_password": "pharma123", "new_password": "pharma123"}, headers=h).status_code, 400)
        self.assertEqual(self.client.post(url, json={"current_password": "pharma123", "new_password": "newpass99"}, headers=h).status_code, 200)
        self.assertEqual(login(self.client, "pharmacist", "pharma123").status_code, 401)
        self.assertEqual(login(self.client, "pharmacist", "newpass99").status_code, 200)
        sec.clear_failed_logins("login:pharmacist")
        self.assertEqual(self.client.post(url, json={"current_password": "x", "new_password": "newpass99"}).status_code, 401)

    def test_real_start_has_one_owner_and_no_demo_accounts(self):
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "Owner-Pass-2026"
        try:
            Base.metadata.drop_all(bind=engine)
            Base.metadata.create_all(bind=engine)
            db = SessionLocal()
            seed_database(db)
            names = [u.username for u in db.query(User)]
            db.close()
            self.assertEqual(names, ["admin"])
            self.assertEqual(login(self.client, "admin", "admin123").status_code, 401)
            self.assertEqual(login(self.client, "admin", "Owner-Pass-2026").status_code, 200)
        finally:
            os.environ["PHARMACORE_DEMO_DATA"] = "1"
            os.environ.pop("PHARMACORE_ADMIN_PASSWORD")


if __name__ == "__main__":
    unittest.main()

