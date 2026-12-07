"""Roles and permissions: who sees what. Runs on an isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_roles_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'roles.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "shift_manager": ("shift", "shift123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}


class RolesTests(unittest.TestCase):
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
        cls.tok = {}
        cls.me = {}
        for role, (u, p) in LOGINS.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (role, r.text)
            cls.tok[role] = r.json()["access_token"]
            cls.me[role] = r.json()["user"]

        branch_id = cls.me["shift_manager"]["branch_id"]
        opened = cls.client.post(
            "/api/shifts/open",
            json={"branch_id": branch_id, "opening_cash": 0},
            headers={"Authorization": f"Bearer {cls.tok['admin']}"},
        )
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path):
        return self.client.get(path, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def send(self, role, method, path, body=None):
        return self.client.request(method, path, json=body, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def test_login_returns_permissions(self):
        self.assertIn("finance", self.me["admin"]["permissions"]["pages"])
        self.assertEqual(self.me["delivery"]["permissions"]["pages"], ["dashboard", "hours", "delivery"])
        self.assertTrue(self.me["admin"]["permissions"]["see_profit"])
        for r in ("shift_manager", "pharmacist", "assistant", "cashier", "delivery"):
            self.assertFalse(self.me[r]["permissions"]["see_profit"], r)
        # Owner's rule: any role that works a drawer can close it; delivery never works a drawer.
        for r in ("shift_manager", "pharmacist", "assistant", "cashier"):
            self.assertTrue(self.me[r]["permissions"]["close_shift"], r)
        self.assertFalse(self.me["delivery"]["permissions"]["close_shift"])

    def test_dashboard_hides_profit_for_everyone_but_admin(self):
        adm = self.get("admin", "/api/dashboard/summary").json()
        self.assertIn("total_profit_today", adm["kpis"])
        for r in ("shift_manager", "pharmacist", "cashier"):
            d = self.get(r, "/api/dashboard/summary").json()
            self.assertNotIn("total_profit_today", d["kpis"], r)
            self.assertNotIn("inventory_value_cost", d["kpis"], r)
            self.assertTrue(all("profit" not in row for row in d["sales_chart"]), r)

    def test_finance_is_admin_only(self):
        self.assertEqual(self.get("admin", "/api/finance/summary").status_code, 200)
        for r in ("shift_manager", "pharmacist", "assistant", "cashier", "delivery"):
            self.assertEqual(self.get(r, "/api/finance/summary").status_code, 403, r)

    def test_reports_hide_profit(self):
        adm = self.get("admin", "/api/reports/analytics").json()
        self.assertIn("total_profit", adm["summary"])
        sm = self.get("shift_manager", "/api/reports/analytics").json()
        self.assertNotIn("total_profit", sm["summary"])
        self.assertEqual(sm["highest_profit"], [])
        self.assertTrue(all("profit" not in m for m in sm["most_sold"]))
        self.assertEqual(self.get("shift_manager", "/api/reports/export?report_type=financial&fmt=xlsx").status_code, 403)

    def test_staff_list_visibility(self):
        adm = self.get("admin", "/api/users").json()
        self.assertTrue(any(u["salary"] > 0 for u in adm))
        # the shift manager was folded into pharmacist: both see the staff list, salaries stay hidden
        for r in ("shift_manager", "pharmacist"):
            rr = self.get(r, "/api/users")
            self.assertEqual(rr.status_code, 200, r)
            self.assertTrue(all(u["salary"] == 0 for u in rr.json()), r)
        for r in ("assistant", "cashier", "delivery"):
            self.assertEqual(self.get(r, "/api/users").status_code, 403, r)

    def test_only_admin_creates_staff_and_role_is_validated(self):
        body = {"username": "newguy", "password": "secret123", "full_name_en": "New", "full_name_ar": "جديد", "role": "delivery", "salary": 0}
        self.assertEqual(self.send("shift_manager", "POST", "/api/users", body).status_code, 403)
        self.assertEqual(self.send("admin", "POST", "/api/users", {**body, "role": "wizard"}).status_code, 400)
        # non-owner roles must belong to a branch (owner decision)
        self.assertEqual(self.send("admin", "POST", "/api/users", body).status_code, 400)
        branch_id = self.get("admin", "/api/branches").json()[0]["id"]
        self.assertEqual(self.send("admin", "POST", "/api/users", {**body, "branch_id": branch_id}).status_code, 200)

    def test_last_admin_and_self_protection(self):
        me = self.me["admin"]["id"]
        r = self.send("admin", "PUT", f"/api/users/{me}", {"is_active": False})
        self.assertEqual(r.status_code, 400)
        r = self.send("admin", "PUT", f"/api/users/{me}", {"role": "cashier"})
        self.assertEqual(r.status_code, 400)

    def test_attendance_visibility_and_my_hours(self):
        # everyone can open their own hours
        for r in LOGINS:
            self.assertEqual(self.get(r, "/api/attendance/me").status_code, 200, r)
        self.send("delivery", "POST", "/api/attendance/toggle")
        mine = self.get("delivery", "/api/attendance/me").json()
        self.assertTrue(mine["checked_in_now"])
        self.assertTrue(all(rec["user_id"] == self.me["delivery"]["id"] for rec in mine["records"]))
        # delivery sees only his own rows in the general list
        rows = self.get("delivery", "/api/attendance").json()
        self.assertTrue(rows and all(rec["user_id"] == self.me["delivery"]["id"] for rec in rows))
        # admin sees everyone
        ids = {rec["user_id"] for rec in self.get("admin", "/api/attendance").json()}
        self.assertGreater(len(ids), 1)

    def test_discount_caps_follow_the_role_family(self):
        # assistant behaves like cashier (10% cap), shift manager like pharmacist (20% cap)
        meds = self.get("admin", "/api/medicines").json()
        med = next(m for m in (meds["items"] if isinstance(meds, dict) else meds) if m.get("total_stock", m.get("stock", 1)) > 0)
        branch = self.me["admin"]["branch_id"]
        line = {"medicine_id": med["id"], "quantity": 1, "unit": "box"}
        base = {"branch_id": branch, "items": [line], "payment_method": "cash", "amount_paid": 100000}
        r = self.send("assistant", "POST", "/api/sales", {**base, "discount_amount": 5000})
        self.assertEqual(r.status_code, 403, r.text)
        r = self.send("shift_manager", "POST", "/api/sales", {**base, "discount_amount": 5000})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("20%", r.text)


if __name__ == "__main__":
    unittest.main()
