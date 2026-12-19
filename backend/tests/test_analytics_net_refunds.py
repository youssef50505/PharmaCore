"""Analytics, branch comparison, owner KPI and the dashboard count a refund as a negative on the day it was made
(docs/accounting-rules.md), the same as the profit and loss report. The sale keeps counting on its sale day."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_anet_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'an.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AnalyticsNetOfRefundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            # this test is about a refund netting out, and it writes its sale lines in boxes: keep the pack at 1
            # so a box and a tablet are the same unit and the figures below are the refund's, not the pack's
            med.strips_per_box, med.tablets_per_strip = 1, 1
            noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            cls.today, cls.yesterday = noon.date(), (noon - timedelta(days=1)).date()

            def sale(n, total, cost, tax, when, status="completed"):
                s = Sale(invoice_number=f"AN-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=total - tax, tax_amount=tax,
                         total_amount=total, total_cost=cost, status=status, created_at=when)
                db.add(s)
                db.flush()
                return s

            s1 = sale(1, 200, 80, 0, noon)                                   # today, kept
            db.add(SaleItem(sale_id=s1.id, medicine_id=med.id, medicine_name_en="M", medicine_name_ar="د", quantity=2,
                            unit_price=100, unit_cost=40, line_total=200, unit="box"))
            r = sale(2, 114, 50, 14, noon - timedelta(days=1), "refunded")  # yesterday, refunded today
            db.add(SaleItem(sale_id=r.id, medicine_id=med.id, medicine_name_en="M", medicine_name_ar="د", quantity=1,
                            unit_price=114, unit_cost=50, line_total=114, unit="box"))
            db.add(StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                                 reference_type="REFUND", reference_id=r.id, created_at=noon))
            sale(3, 100, 40, 0, noon - timedelta(days=1))              # yesterday, kept
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_analytics_daily_series_and_summary(self):
        d = self.c.get(f"/api/reports/analytics?date_from={self.yesterday}&date_to={self.today}", headers=self.h).json()
        days = {r["date"]: r for r in d["daily"]}
        # yesterday: 114 + 100 sold; today: 200 sold, 114 refunded
        self.assertEqual(days[self.yesterday.isoformat()]["sales"], 214.0)
        self.assertEqual(days[self.today.isoformat()]["sales"], 200.0 - 114.0)
        # profit today: 120 on the new sale, minus the refunded sale's net revenue (100) and plus its cost back (50)
        self.assertEqual(days[self.today.isoformat()]["profit"], 120.0 - (100.0 - 50.0))
        self.assertEqual(d["summary"]["total_sales"], 300.0)
        self.assertEqual(d["summary"]["total_transactions"], 2)  # the fully refunded invoice is not an invoice any more
        # money adds up: the daily series sums to the summary
        self.assertAlmostEqual(sum(r["sales"] for r in d["daily"]), d["summary"]["total_sales"], places=2)

    def test_branch_comparison_net(self):
        d = self.c.get(f"/api/reports/branch-comparison?date_from={self.yesterday}&date_to={self.today}", headers=self.h).json()
        self.assertEqual(d["totals"]["total_sales"], 300.0)
        self.assertEqual(d["totals"]["invoices"], 2)

    def test_owner_kpi_today_is_net_of_the_refund(self):
        d = self.c.get("/api/kpi/owner", headers=self.h).json()
        self.assertEqual(d["today"]["revenue"], 86.0)
        self.assertEqual(d["yesterday"]["revenue"], 214.0)
        self.assertEqual(d["payment_split"]["other"] + d["payment_split"]["cash"] + d["payment_split"]["card"], 86.0)

    def test_dashboard_cards_and_chart_are_net(self):
        d = self.c.get("/api/dashboard/summary?period=daily", headers=self.h).json()
        self.assertEqual(d["kpis"]["total_sales_today"], 86.0)
        chart = d["sales_chart"]
        self.assertEqual(chart[-1]["sales"], 86.0)
        self.assertEqual(chart[-2]["sales"], 214.0)

    def test_per_cashier_figures_take_the_refund_off_the_cashier_who_sold(self):
        d = self.c.get(f"/api/reports/analytics?date_from={self.yesterday}&date_to={self.today}", headers=self.h).json()
        admin = [e for e in d["employee_performance"] if e["name_en"] and e["revenue"]]
        self.assertEqual(len(admin), 1)
        self.assertEqual(admin[0]["revenue"], 300.0)       # 200 + 114 + 100 sold, 114 refunded
        self.assertEqual(admin[0]["transactions"], 2)      # the fully refunded invoice is not counted
        k = self.c.get("/api/kpi/owner", headers=self.h).json()
        self.assertEqual(k["top_staff"][0]["total"], 86.0)  # today: 200 sold, 114 refunded
        self.assertGreaterEqual(k["top_staff"][0]["invoices"], 0)

    def test_customer_books_take_the_whole_invoice_back_once_and_skip_the_return_settled_one(self):
        """The customer books' whole-invoice refund path, which had no test of its own before this.

        An invoice of 114 refunded in full with a REFUND movement comes off that customer's revenue net of the 14 tax
        inside it, and counts as one refunded invoice. An invoice settled through a return is booked per return on
        each return's day, so this path has to skip it. The rule itself lives in shared/refund_days.py now; this pins
        what the report reads from it.
        """
        from app.models import Customer, SaleReturn
        from app.modules.analytics.reports_customer_books import _subtract_whole_invoice_refunds
        noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
        midnight = noon.replace(hour=0, minute=0)
        lo, hi = midnight - timedelta(days=6), midnight + timedelta(days=1)
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            cust = Customer(name_en="Books", name_ar="كتب", phone="01000000009")
            db.add(cust)
            db.flush()
            whole = Sale(invoice_number="AN-CB1", branch_id=br.id, cashier_id=admin.id, customer_id=cust.id,
                         subtotal=100, tax_amount=14, total_amount=114, status="refunded",
                         created_at=noon - timedelta(days=3))
            settled = Sale(invoice_number="AN-CB2", branch_id=br.id, cashier_id=admin.id, customer_id=cust.id,
                           subtotal=50, tax_amount=0, total_amount=50, status="refunded",
                           created_at=noon - timedelta(days=2))
            db.add_all([whole, settled])
            db.flush()
            db.add_all([
                StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                              reference_type="REFUND", reference_id=whole.id, created_at=noon),
                StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                              reference_type="REFUND", reference_id=settled.id, created_at=noon),
                SaleReturn(sale_id=settled.id, branch_id=br.id, user_id=admin.id, refund_amount=50, created_at=noon),
            ])
            db.commit()
            books: dict = {}
            _subtract_whole_invoice_refunds(db, books, lo, hi, br.id)
            book = books[cust.id]
            # the class shares one database: take the fixture back out so the other tests keep their numbers
            db.query(SaleReturn).filter(SaleReturn.sale_id == settled.id).delete()
            db.query(StockMovement).filter(StockMovement.reference_type == "REFUND",
                                           StockMovement.reference_id.in_((whole.id, settled.id))).delete()
            db.query(Sale).filter(Sale.id.in_((whole.id, settled.id))).delete()
            db.delete(cust)
            db.commit()
        finally:
            db.close()
        self.assertEqual(float(book["revenue"]), -100.0)  # 114 back, less the 14 tax inside it
        self.assertEqual(book["refunded_invoices"], 1)    # the return-settled invoice is not a whole refund

    def test_per_medicine_and_category_take_the_refund_back(self):
        d = self.c.get(f"/api/reports/analytics?date_from={self.yesterday}&date_to={self.today}", headers=self.h).json()
        top = d["most_sold"][0]
        self.assertEqual(top["revenue"], 200.0)       # 200 + 114 sold, 114 refunded in the window
        self.assertEqual(top["units_sold"], 2)        # 2 + 1 sold, 1 back
        self.assertEqual(top["profit"], 200.0 - 80.0)
        self.assertEqual(sum(c["revenue"] for c in d["category_breakdown"]), 200.0)
        # a window that ends before the refund still shows the sale
        d2 = self.c.get(f"/api/reports/analytics?date_from={self.yesterday}&date_to={self.yesterday}", headers=self.h).json()
        self.assertEqual(d2["most_sold"][0]["units_sold"], 1)


if __name__ == "__main__":
    unittest.main()
