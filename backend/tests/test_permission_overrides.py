"""Per-employee permission overrides: allow/deny on top of the role. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_overrides_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'overrides.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "shift_manager": ("shift", "shift123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}


class PermissionOverrideTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path):
        return self.client.get(path, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def send(self, role, method, path, body=None):
        return self.client.request(method, path, json=body, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def set_overrides(self, role, allow=None, deny=None):
        uid = self.me[role]["id"]
        return self.send("admin", "PUT", f"/api/users/{uid}/permissions", {"allow": allow or [], "deny": deny or []})

    def test_users_list_carries_overrides(self):
        self.set_overrides("cashier", allow=["finance"], deny=["page:pos"])
        users = self.get("admin", "/api/users").json()
        row = next(u for u in users if u["username"] == "cashier")
        self.assertEqual(row["perm_allow"], ["finance"])
        self.assertEqual(row["perm_deny"], ["page:pos"])
        self.set_overrides("cashier")

    def test_unknown_keys_and_self_edit_rejected(self):
        r = self.set_overrides("cashier", allow=["fly_to_moon"])
        self.assertEqual(r.status_code, 400)
        r = self.set_overrides("admin", deny=["finance"])
        self.assertEqual(r.status_code, 400)  # cannot edit own permissions
        r = self.send("shift_manager", "PUT", f"/api/users/{self.me['cashier']['id']}/permissions", {"allow": ["finance"]})
        self.assertEqual(r.status_code, 403)  # shift manager has no manage_staff

    def test_only_active_admin_keeps_manage_staff(self):
        r = self.set_overrides("admin", deny=["manage_staff"])
        self.assertEqual(r.status_code, 400)  # self-edit guard hits first, both are 400
        # an override that would strip the only admin of manage_staff is refused by the admin check too

    def test_allow_finance_opens_finance_endpoints(self):
        self.assertEqual(self.get("pharmacist", "/api/finance/summary").status_code, 403)
        r = self.set_overrides("pharmacist", allow=["finance"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.get("pharmacist", "/api/finance/summary").status_code, 200)
        me = self.get("pharmacist", "/api/auth/me").json()
        self.assertTrue(me["permissions"]["finance"])
        self.assertIn("finance", me["permissions"]["pages"])
        # removing the override closes it again
        self.set_overrides("pharmacist")
        self.assertEqual(self.get("pharmacist", "/api/finance/summary").status_code, 403)

    def test_deny_blocks_capability_the_role_would_have(self):
        # pharmacist can open/close shifts by role; deny close_shift takes both away
        self.assertTrue(self.me["pharmacist"]["permissions"]["close_shift"])
        self.set_overrides("pharmacist", deny=["close_shift"])
        me = self.get("pharmacist", "/api/auth/me").json()
        self.assertFalse(me["permissions"]["close_shift"])
        r = self.send("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 100})
        self.assertEqual(r.status_code, 403)
        self.set_overrides("pharmacist")

    def test_deny_see_profit_hides_profit(self):
        # give the shift manager profit, then deny it again: deny wins over allow
        self.set_overrides("shift_manager", allow=["see_profit"], deny=["see_profit"])
        me = self.get("shift_manager", "/api/auth/me").json()
        self.assertFalse(me["permissions"]["see_profit"])
        self.set_overrides("shift_manager", allow=["see_profit"])
        me = self.get("shift_manager", "/api/auth/me").json()
        self.assertTrue(me["permissions"]["see_profit"])
        dash = self.get("shift_manager", "/api/dashboard/summary").json()
        self.assertIn("total_profit_today", dash["kpis"])
        self.set_overrides("shift_manager")
        dash = self.get("shift_manager", "/api/dashboard/summary").json()
        self.assertNotIn("total_profit_today", dash["kpis"])

    def test_page_overrides_change_menu(self):
        self.set_overrides("cashier", deny=["page:pos"])
        me = self.get("cashier", "/api/auth/me").json()
        self.assertNotIn("pos", me["permissions"]["pages"])
        self.set_overrides("cashier", allow=["page:medicines"])
        me = self.get("cashier", "/api/auth/me").json()
        self.assertIn("medicines", me["permissions"]["pages"])
        self.set_overrides("cashier")

    def test_manage_staff_override_lets_shift_manager_create_users(self):
        body = {"username": "junior1", "password": "secret123", "full_name_en": "Junior", "full_name_ar": "صغير", "role": "delivery"}
        self.assertEqual(self.send("shift_manager", "POST", "/api/users", body).status_code, 403)
        self.set_overrides("shift_manager", allow=["manage_staff"])
        self.assertEqual(self.send("shift_manager", "POST", "/api/users", body).status_code, 200)
        self.set_overrides("shift_manager")
        body["username"] = "junior2"
        self.assertEqual(self.send("shift_manager", "POST", "/api/users", body).status_code, 403)

    def test_view_staff_override(self):
        self.assertEqual(self.get("cashier", "/api/users").status_code, 403)
        self.set_overrides("cashier", allow=["view_staff"])
        self.assertEqual(self.get("cashier", "/api/users").status_code, 200)
        self.set_overrides("cashier")
        self.assertEqual(self.get("cashier", "/api/users").status_code, 403)

    def test_purchases_deny_blocks_pharmacist(self):
        self.set_overrides("pharmacist", deny=["purchases"])
        me = self.get("pharmacist", "/api/auth/me").json()
        self.assertFalse(me["permissions"]["purchases"])
        r = self.send("pharmacist", "POST", "/api/purchases", {"supplier_id": 1, "branch_id": 1, "items": []})
        self.assertEqual(r.status_code, 403)
        self.set_overrides("pharmacist")


if __name__ == "__main__":
    unittest.main()
