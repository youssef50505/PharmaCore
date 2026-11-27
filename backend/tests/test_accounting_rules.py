"""Accounting rules (docs/accounting-rules.md): revenue is net of tax, refunds count on the refund day as a negative,
and net profit deducts payroll (recorded salaries, or an estimate that is clearly labelled when none is recorded)."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_acct_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Medicine, Sale, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AccountingRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            cls.payroll = sum(float(u.salary or 0) for u in db.query(User).filter(User.is_active == True).all())  # noqa: E712

            def sale(n, total, cost, tax, when, status="completed"):
                s = Sale(invoice_number=f"AR-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=total - tax, tax_amount=tax,
                         total_amount=total, total_cost=cost, status=status, created_at=when)
                db.add(s)
                db.flush()
                return s

            sale(1, 114, 50, 14, datetime(2019, 3, 5, 10))   # March: 100 net revenue, 14 tax
            # sold in March, refunded in April: April shows a negative, March keeps the sale
            r = sale(2, 57, 20, 7, datetime(2019, 3, 20, 10), status="refunded")
            db.add(StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                                 reference_type="REFUND", reference_id=r.id, created_at=datetime(2019, 4, 2, 9)))
            sale(3, 200, 80, 0, datetime(2019, 4, 10, 10))
            # refunded with no movement row (legacy): treated as refunded on the sale day, so it nets to zero
            sale(4, 999, 500, 0, datetime(2019, 4, 11, 10), status="refunded")
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def pnl(self, month):
        r = self.c.get(f"/api/reports/profit-loss?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_revenue_is_net_of_tax_and_tax_is_its_own_line(self):
        d = self.pnl("2019-03")
        self.assertEqual(d["revenue"], 150.0)  # 100 + 50 (sale 2 stays in its sale month)
        self.assertEqual(d["info"]["tax_collected"], 21.0)
        self.assertEqual(d["cogs"], 70.0)

    def test_refund_counts_on_refund_day_as_negative(self):
        d = self.pnl("2019-04")
        self.assertEqual(d["revenue"], 200.0 - 50.0)  # sale 3 minus the March sale refunded in April
        self.assertEqual(d["info"]["tax_collected"], -7.0)
        self.assertEqual(d["cogs"], 80.0 - 20.0)
        self.assertEqual(d["info"]["refunds_total"], 50.0 + 999.0)

    def test_net_profit_deducts_estimated_payroll_when_not_recorded(self):
        d = self.pnl("2019-03")
        i = d["info"]
        self.assertTrue(i["payroll_estimated"])
        self.assertEqual(i["payroll_estimate_deducted"], round(self.payroll, 2))
        self.assertEqual(d["net_profit"], round(d["gross_profit"] - d["total_expenses"] - self.payroll, 2))
        self.assertEqual(i["net_profit_before_estimated_payroll"], round(d["gross_profit"] - d["total_expenses"], 2))

    def test_recorded_salaries_replace_the_estimate(self):
        db = SessionLocal()
        try:
            br = db.query(Branch).order_by(Branch.id).first()
            db.add(Expense(branch_id=br.id, category="salaries", description="pay", amount=self.payroll, expense_date=date(2019, 5, 28)))
            db.commit()
        finally:
            db.close()
        d = self.pnl("2019-05")
        self.assertFalse(d["info"]["payroll_estimated"])
        self.assertEqual(d["info"]["payroll_estimate_deducted"], 0.0)
        self.assertEqual(d["net_profit"], round(-self.payroll, 2))

    def test_finance_summary_matches_rules(self):
        r = self.c.get("/api/finance/summary?date_from=2019-03-01&date_to=2019-03-31", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        p = r.json()["pnl"]
        self.assertEqual(p["revenue"], 150.0)
        self.assertEqual(p["tax_collected"], 21.0)
        self.assertEqual(p["net_profit"], p["net_profit_after_unrecorded_payroll"])
        self.assertEqual(p["net_profit"], round(p["gross_profit"] - p["operating_expenses"] - p["payroll_not_recorded"], 2))


if __name__ == "__main__":
    unittest.main()
