"""Role-based dashboards: each role gets the dashboard that matches his job. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dash_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dash.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "shift_manager": ("shift", "shift123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}


class RoleDashboardTests(unittest.TestCase):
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

    def test_owner_keeps_full_dashboard(self):
        d = self.get("admin", "/api/dashboard/summary").json()
        self.assertEqual(d["role_view"], "owner")
        for key in ("total_sales_today", "total_profit_today", "total_medicines", "inventory_value_cost"):
            self.assertIn(key, d["kpis"], key)
        self.assertIn("best_sellers", d)

    def test_shift_manager_gets_shift_view(self):
        d = self.get("shift_manager", "/api/dashboard/summary").json()
        self.assertEqual(d["role_view"], "shift")
        self.assertIn("total_sales_today", d["kpis"])
        self.assertNotIn("total_profit_today", d["kpis"])
        self.assertIn("shift_results", d)
        for row in d["shift_results"]:
            self.assertIn("sales_total", row)
            self.assertIn("transactions", row)
            # drawer figures stay owner-only
            self.assertNotIn("expected_cash", row)
            self.assertNotIn("difference", row)

    def test_counter_roles_get_own_sales_only(self):
        for role in ("pharmacist", "assistant", "cashier"):
            d = self.get(role, "/api/dashboard/summary").json()
            self.assertEqual(d["role_view"], "sales", role)
            # own-sales payload: no pharmacy-wide stock/expiry keys, no profit anywhere
            self.assertIn("total_sales_today", d["kpis"])
            self.assertIn("transactions_today", d["kpis"])
            self.assertNotIn("total_medicines", d["kpis"], role)
            self.assertNotIn("total_profit_today", d["kpis"], role)
            self.assertNotIn("inventory_value_cost", d["kpis"], role)
            self.assertTrue(all("profit" not in row for row in d["sales_chart"]), role)
            self.assertNotIn("best_sellers", d, role)

    def test_cashier_recent_transactions_are_his_own(self):
        d = self.get("cashier", "/api/dashboard/summary").json()
        mine = self.me["cashier"]["full_name_en"]
        txs = d["recent_transactions"]
        self.assertTrue(txs, "seed should contain sales for the cashier")
        self.assertTrue(all(t["cashier_name"] == mine for t in txs))
        # and his "today" numbers are consistent with a same-day sum
        today_sum = sum(t["total_amount"] for t in txs if t["created_at"][:10] == __import__("datetime").date.today().isoformat() and t["status"] == "completed")
        self.assertAlmostEqual(d["kpis"]["total_sales_today"], round(today_sum, 2), places=2)
        self.assertEqual(d["kpis"]["transactions_today"], sum(1 for t in txs if t["created_at"][:10] == __import__("datetime").date.today().isoformat()))

    def test_every_role_can_open_a_dashboard(self):
        for role in LOGINS:
            pages = self.get(role, "/api/auth/me").json()["permissions"]["pages"]
            # the assistant only has the POS and his hours, no dashboard
            self.assertTrue(pages, role)
            if role not in ("assistant", "cashier"):
                self.assertIn("dashboard", pages, role)


if __name__ == "__main__":
    unittest.main()

