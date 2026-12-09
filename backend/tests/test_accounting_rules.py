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
from app.models import Branch, Expense, Medicine, Sale, Shift, StockMovement, User  # noqa: E402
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
            # The month a pharmacy actually has: an expense, a drawer cash-out, and a drawer that counted short.
            # A tie test that leaves these out passes exactly where the product breaks (#1463, #1416).
            db.add(Expense(branch_id=br.id, category="rent", amount=40, description="April rent",
                           expense_date=date(2019, 4, 5), recorded_by=admin.id, created_at=datetime(2019, 4, 5, 9)))
            shift = Shift(branch_id=br.id, opened_by=admin.id, opening_cash=100, status="closed",
                          opened_at=datetime(2019, 4, 30, 9), closed_at=datetime(2019, 4, 30, 21),
                          expected_cash=368, counted_cash=365, difference=-3, difference_reason="counted short")
            db.add(shift)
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

    def test_vat_report_matches_the_profit_and_loss_tax_line(self):
        for month, collected, refunded in (("2019-03", 21.0, 0.0), ("2019-04", 0.0, 7.0)):
            v = self.c.get(f"/api/reports/vat?month={month}", headers=self.h).json()
            self.assertEqual(v["tax_collected"], collected)
            self.assertEqual(v["tax_refunded"], refunded)
            self.assertEqual(v["net_tax_due"], self.pnl(month)["info"]["tax_collected"])
            self.assertEqual(v["net_taxable_sales"], self.pnl(month)["revenue"])
            self.assertAlmostEqual(sum(d["net_tax"] for d in v["days"]), v["net_tax_due"], places=2)
            self.assertFalse(v["input_vat_recorded"])
        cashier = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}).json()["access_token"]
        r = self.c.get("/api/reports/vat?month=2019-03", headers={"Authorization": f"Bearer {cashier}"})
        self.assertEqual(r.status_code, 403)

    def test_reconciliation_daily_rows_equal_the_period_and_the_sales_minus_refunds(self):
        """Ledger check: per-day rows add up to the period rows, and revenue + tax = sales minus refunds (gross)."""
        from app.modules.finance.accounting import sale_effects, totals
        db = SessionLocal()
        try:
            lo, hi = datetime(2019, 3, 1), datetime(2019, 5, 1)
            whole = totals(sale_effects(db, lo, hi))
            daily = totals(sale_effects(db, lo, hi, by_day=True))
            for k in ("sales_total", "sales_tax", "sales_cost", "refund_total", "refund_tax", "refund_cost", "revenue", "tax", "cogs"):
                self.assertEqual(whole[k], daily[k], k)
            self.assertEqual(whole["revenue"] + whole["tax"], whole["sales_total"] - whole["refund_total"])
            # sales 114 + 57 + 200 + 999, refunds 57 + 999 (legacy one nets to zero on its sale day)
            self.assertEqual(whole["sales_total"] - whole["refund_total"], 114 + 200)
        finally:
            db.close()

    def test_ledger_is_balanced_and_agrees_with_the_profit_and_loss(self):
        for month, last in (("2019-03", "2019-03-31"), ("2019-04", "2019-04-30")):
            tb = self.c.get(f"/api/ledger/trial-balance?date_from={month}-01&date_to={last}", headers=self.h).json()
            self.assertTrue(tb["balanced"])
            self.assertEqual(tb["total_debit"], tb["total_credit"])
            for a in tb["accounts"]:
                # the invariant the brought-forward fix adds: what the account carried + what moved = where it ends,
                # and the movement is its own debit and credit. A regression in opening_balances breaks this first.
                self.assertAlmostEqual(a["period_balance"], a["debit"] - a["credit"], places=2, msg=a["code"])
                self.assertAlmostEqual(a["balance"], a["opening_balance"] + a["debit"] - a["credit"], places=2, msg=a["code"])
            self.assertFalse(tb["opening_balances_recorded"])
            self.assertAlmostEqual(tb["net_income"], self.pnl(month)["info"]["net_profit_before_estimated_payroll"], places=2)
            vat = {a["code"]: a for a in tb["accounts"]}.get("2100")
            # the month's own movement, not the account's balance: the VAT report is a month figure, and the trial
            # balance now carries what the account held before the month (#2546)
            self.assertAlmostEqual(-vat["period_balance"], self.c.get(f"/api/reports/vat?month={month}", headers=self.h).json()["net_tax_due"], places=2)
        j = self.c.get("/api/ledger/journal?date_from=2019-04-01&date_to=2019-04-30", headers=self.h).json()
        self.assertTrue(j["entries"])
        for e in j["entries"]:
            self.assertAlmostEqual(sum(l["debit"] for l in e["lines"]), sum(l["credit"] for l in e["lines"]), places=2)

    def test_ledger_is_owner_only_and_checks_the_period(self):
        cashier = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}).json()["access_token"]
        r = self.c.get("/api/ledger/trial-balance?date_from=2019-03-01&date_to=2019-03-31", headers={"Authorization": f"Bearer {cashier}"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get("/api/ledger/journal?date_from=2019-04-02&date_to=2019-04-01", headers=self.h).status_code, 400)
        self.assertEqual(self.c.get("/api/ledger/journal?date_from=2015-01-01&date_to=2019-04-01", headers=self.h).status_code, 400)
        self.assertEqual(self.c.get("/api/ledger/accounts", headers=self.h).status_code, 200)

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
