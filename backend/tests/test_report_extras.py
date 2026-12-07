"""Profit and loss and product movement reports: exact Decimal numbers, owner/role gates, read only. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_extras_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Medicine, MedicineBatch, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


class ReportExtrasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            meds = db.query(Medicine).order_by(Medicine.id).limit(3).all()
            cls.sold_id = meds[0].id

            def sale(n, total, cost, tax, when, status="completed", refunded_at=None):
                s = Sale(invoice_number=f"RX-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=total - tax, tax_amount=tax,
                         total_amount=total, total_cost=cost, status=status, created_at=when, refunded_at=refunded_at)
                db.add(s)
                db.flush()
                return s

            sale(1, 100.10, 60.05, 10.10, datetime(2020, 2, 5, 10))
            sale(2, 50.20, 30.10, 0, datetime(2020, 2, 20, 10))
            # a hand-made row in this fixture, given `refunded_at` because the sale-day fallback is gone (#2154):
            # refunded the next day, so its reversal has a day of its own and lands in February
            sale(3, 999, 500, 0, datetime(2020, 2, 21, 10), status="refunded",
                 refunded_at=datetime(2020, 2, 22, 10))
            sale(4, 80, 40, 0, datetime(2020, 1, 15, 10))                         # previous month
            for cat, amt, day in (("rent", 30.30, 3), ("utilities", 10.10, 9), ("salaries", 20, 28)):
                db.add(Expense(branch_id=br.id, category=cat, description=cat + " x", amount=amt, expense_date=date(2020, 2, day)))
            db.add(Expense(branch_id=br.id, category="supplier_payment", description="not opex", amount=500, expense_date=date(2020, 2, 4)))
            today_sale = sale(5, 90, 50, 0, clock.now())
            db.add(SaleItem(sale_id=today_sale.id, medicine_id=cls.sold_id, medicine_name_en="m", quantity=3, unit="box", unit_price=30, unit_cost=16, line_total=90))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def pl(self, role="admin", month="2020-02", extra=""):
        return self.c.get(f"/api/reports/profit-loss?month={month}{extra}", headers=self.h[role])

    def test_profit_and_loss_numbers(self):
        d = self.pl().json()
        self.assertEqual((d["revenue"], d["cogs"], d["gross_profit"]), (140.20, 90.15, 50.05))  # revenue is net of tax (10.10)
        self.assertEqual(d["total_expenses"], 60.40)  # supplier payment is not an operating expense
        self.assertEqual(d["info"]["net_profit_before_estimated_payroll"], -10.35)
        self.assertEqual(d["net_profit"], round(-10.35 - d["info"]["payroll_estimate_deducted"], 2))  # unrecorded payroll is deducted
        self.assertTrue(d["info"]["payroll_estimated"])
        self.assertEqual(d["gross_margin_pct"], 35.7)
        self.assertEqual(d["info"]["refunded_total"], 999.0)
        self.assertEqual(d["info"]["tax_collected"], 10.10)
        self.assertEqual({e["category"]: e["amount"] for e in d["expenses"]}, {"rent": 30.30, "utilities": 10.10, "salaries": 20.0})
        self.assertEqual(d["previous"]["month"], "2020-01")
        self.assertEqual(d["previous"]["revenue"], 80.0)
        self.assertEqual(d["previous"]["revenue_change_pct"], 75.2)

    def test_empty_month_and_bad_input(self):
        d = self.pl(month="2019-05").json()
        self.assertEqual((d["revenue"], d["net_profit"], d["gross_margin_pct"], d["previous"]["revenue_change_pct"]), (0, -d["info"]["payroll_estimate_deducted"], 0.0, None))
        self.assertEqual(self.pl(month="2020-13").status_code, 400)
        self.assertEqual(self.pl(month="nope").status_code, 400)
        self.assertEqual(self.pl(extra="&branch_id=999").status_code, 400)

    def test_owner_only_and_exports(self):
        for role in ("pharmacist", "cashier"):
            self.assertEqual(self.pl(role).status_code, 403, role)
            self.assertEqual(self.c.get("/api/reports/profit-loss/export?month=2020-02", headers=self.h[role]).status_code, 403, role)
        pdf = self.c.get("/api/reports/profit-loss/export?month=2020-02&fmt=pdf&lang=ar", headers=self.h["admin"])
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        x = self.c.get("/api/reports/profit-loss/export?month=2020-02&fmt=xlsx&lang=ar", headers=self.h["admin"])
        ws = load_workbook(io.BytesIO(x.content)).active
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws["A1"].value, "البند")
        self.assertEqual(ws["B2"].value, 140.2)

    def test_product_movement(self):
        d = self.c.get("/api/reports/product-movement?days=7&limit=50", headers=self.h["admin"]).json()
        db = SessionLocal()
        try:
            since = datetime.combine(clock.today() - timedelta(days=6), datetime.min.time())
            items = [i for i in db.query(SaleItem).join(Sale, Sale.id == SaleItem.sale_id)
                     .filter(Sale.status == "completed", Sale.created_at >= since, SaleItem.medicine_id == self.sold_id)]
            want_rev = sum(i.line_total for i in items)
            want_profit = sum(i.line_total - i.quantity * i.unit_cost for i in items)
            want_slow = sum(b.quantity * b.purchase_price for b in db.query(MedicineBatch).filter(
                MedicineBatch.quantity > 0, MedicineBatch.status == "active", MedicineBatch.expiry_date > clock.today(),
                MedicineBatch.medicine_id.notin_([r["medicine_id"] for r in d["top"]] + [self.sold_id])))
        finally:
            db.close()
        row = next(r for r in d["top"] if r["medicine_id"] == self.sold_id)
        self.assertGreaterEqual(row["boxes_sold"], 3)
        self.assertAlmostEqual(row["revenue"], want_rev, places=2)
        self.assertAlmostEqual(row["profit"], want_profit, places=2)
        self.assertEqual([r["revenue"] for r in d["top"]], sorted((r["revenue"] for r in d["top"]), reverse=True))
        self.assertNotIn(self.sold_id, [r["medicine_id"] for r in d["slow"]])
        self.assertTrue(set(r["medicine_id"] for r in d["slow"]).isdisjoint(r["medicine_id"] for r in d["top"]))
        self.assertGreaterEqual(d["slow_stock_cost_value"] + 0.01, want_slow)

    def test_movement_roles_and_cost_hidden(self):
        ph = self.c.get("/api/reports/product-movement?days=7", headers=self.h["pharmacist"])
        self.assertEqual(ph.status_code, 200)
        j = ph.json()
        self.assertNotIn("profit", j["top"][0])
        self.assertNotIn("slow_stock_cost_value", j)
        self.assertTrue(all("stock_cost_value" not in r for r in j["slow"]))
        self.assertEqual(self.c.get("/api/reports/product-movement", headers=self.h["cashier"]).status_code, 403)


if __name__ == "__main__":
    unittest.main()
