"""Finance: net profit logic, branch filter, expense validation, edit and delete."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_fin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fin.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Sale, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class FinanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def summary(self, qs=""):
        r = self.c.get("/api/finance/summary" + qs, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_expense_validation_edit_delete(self):
        base = {"branch_id": 1, "category": "rent", "description": "Rent", "amount": 1000, "payment_method": "cash"}
        bad = [dict(base, category="nonsense"), dict(base, branch_id=999), dict(base, payment_method="gold"),
               dict(base, expense_date=(clock.today() + timedelta(days=30)).isoformat())]
        for b in bad:
            self.assertIn(self.c.post("/api/finance/expenses", json=b, headers=self.h).status_code, (400, 404, 422), b)
        before = self.summary()["pnl"]["operating_expenses"]
        r = self.c.post("/api/finance/expenses", json=base, headers=self.h)
        self.assertEqual(r.status_code, 200)
        eid = r.json()["id"]
        self.assertEqual(self.summary()["pnl"]["operating_expenses"], before + 1000)
        r = self.c.put(f"/api/finance/expenses/{eid}", json=dict(base, amount=400), headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.summary()["pnl"]["operating_expenses"], before + 400)
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h).status_code, 200)
        self.assertEqual(self.summary()["pnl"]["operating_expenses"], before)
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h).status_code, 404)

    def test_net_profit_and_period(self):
        s = self.summary("?days=365")
        p = s["pnl"]
        self.assertAlmostEqual(p["net_profit"], round(p["gross_profit"] - p["operating_expenses"] - p["payroll_not_recorded"], 2), places=2)
        self.assertIn("payroll_not_recorded", p)
        self.assertIn("cash_net", p)
        self.assertEqual(s["period_days"], 365)
        r = self.c.get("/api/finance/summary?date_from=2030-02-01&date_to=2030-01-01", headers=self.h)
        self.assertEqual(r.status_code, 400)
        one = self.summary(f"?date_from={clock.today().isoformat()}&date_to={clock.today().isoformat()}")
        self.assertEqual(one["period_days"], 1)

    def test_branch_breakdown_sums(self):
        s = self.summary("?days=365")
        self.assertAlmostEqual(sum(b["revenue"] for b in s["branches"]), s["pnl"]["revenue"], places=2)
        self.assertAlmostEqual(sum(b["net_profit"] for b in s["branches"]), s["pnl"]["net_profit_before_estimated_payroll"], places=2)
        bid = s["branches"][0]["branch_id"]
        one = self.summary(f"?days=365&branch_id={bid}")
        self.assertAlmostEqual(one["pnl"]["revenue"], s["branches"][0]["revenue"], places=2)


if __name__ == "__main__":
    unittest.main()
