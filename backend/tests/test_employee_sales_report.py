"""Per-employee sales report: invoices, totals, discounts, refunds per employee and period. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_empsales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'empsales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

LOGINS = {
    "admin": ("admin", "admin123"),
    "shift_manager": ("shift", "shift123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
}


class EmployeeSalesReportTests(unittest.TestCase):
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

    def test_admin_gets_per_employee_rows(self):
        r = self.get("admin", "/api/reports/employee-sales")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("employees", d)
        self.assertIn("totals", d)
        cashier = next((e for e in d["employees"] if e["user_id"] == self.me["cashier"]["id"]), None)
        self.assertIsNotNone(cashier, "seed has sales by the cashier")
        self.assertGreater(cashier["transactions"], 0)
        self.assertGreater(cashier["total"], 0)
        for key in ("discounts", "refunds_count", "refunds_total", "avg_ticket"):
            self.assertIn(key, cashier)
        # totals add up
        self.assertEqual(d["totals"]["transactions"], sum(e["transactions"] for e in d["employees"]))

    def test_pharmacist_allowed_assistant_not(self):
        # shift manager folded into pharmacist: both old names map to pharmacist, who is allowed
        self.assertEqual(self.get("shift_manager", "/api/reports/employee-sales").status_code, 200)
        self.assertEqual(self.get("pharmacist", "/api/reports/employee-sales").status_code, 200)
        self.assertEqual(self.get("cashier", "/api/reports/employee-sales").status_code, 403)

    def test_shift_manager_cannot_query_another_branch(self):
        own = self.me["shift_manager"]["branch_id"]
        other = own + 9999
        r = self.get("shift_manager", f"/api/reports/employee-sales?branch_id={other}")
        self.assertEqual(r.status_code, 403)

    def test_period_filter_and_validation(self):
        today = clock.today()
        start = today - timedelta(days=7)
        d = self.get("admin", f"/api/reports/employee-sales?date_from={start}&date_to={today}").json()
        self.assertEqual(d["date_from"], start.isoformat())
        self.assertEqual(d["date_to"], today.isoformat())
        r = self.get("admin", f"/api/reports/employee-sales?date_from={today}&date_to={start}")
        self.assertEqual(r.status_code, 400)

    def test_user_filter_and_refund_aggregation(self):
        uid = self.me["cashier"]["id"]
        # refund one of the cashier's completed sales
        sales = self.get("admin", "/api/sales?status=completed&limit=60").json()
        target = next((s for s in sales if s["cashier_id"] == uid and s["branch_id"] == 1), None)  # the shift opened below is on branch 1
        self.assertIsNotNone(target, "seed has a completed sale by the cashier")
        sale_id = target["id"]
        if self.send("admin", "GET", "/api/shifts/current").json().get("shift") is None:  # a refund needs an open shift
            self.send("admin", "POST", "/api/shifts/open", {"opening_cash": 0})
        r = self.send("admin", "POST", f"/api/sales/{sale_id}/refund")
        self.assertEqual(r.status_code, 200, r.text)  # fresh database per file: the seed sale is not refunded yet
        d = self.get("admin", f"/api/reports/employee-sales?user_id={uid}").json()
        self.assertEqual(len(d["employees"]), 1)
        row = d["employees"][0]
        self.assertEqual(row["user_id"], uid)
        self.assertGreaterEqual(row["refunds_count"], 1)
        self.assertGreater(row["refunds_total"], 0)


if __name__ == "__main__":
    unittest.main()
