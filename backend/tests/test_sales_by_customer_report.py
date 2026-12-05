"""Reports: the per-customer sales report ties to the ledger for the same period.

Invoices, revenue net of tax and of the refunds made in the period (accounting.sale_effects rules), and the debt
the customer still owes. Sales with no customer are one row, so the totals always equal the ledger - the test that
fails if the report ever drifts from it. Isolated temporary SQLite database.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custsales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custsales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, StockMovement, User  # noqa: E402
from app.modules.analytics.reports_service import sales_by_customer_report  # noqa: E402
from app.modules.finance.accounting import sale_effects, totals as acct_totals  # noqa: E402
from app.modules.analytics.reports_service import net_figures  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _at(day, hour=10):
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)


class SalesByCustomerReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.end = clock.today() - timedelta(days=400)
            cls.d1, cls.d2, cls.d3 = cls.end - timedelta(days=6), cls.end - timedelta(days=4), cls.end - timedelta(days=1)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).first()
            cls.med_id = med.id
            cls.med_name = med.name_en
            cls.branch_id = b.id

            def customer(en, ar, phone, debt=0.0):
                c = Customer(name_en=en, name_ar=ar, phone=phone, debt_balance=debt, is_active=True)
                db.add(c)
                db.flush()
                return c

            cls.mona = customer("Mona Adel", "منى عادل", "01000000001", 150.0)
            cls.mona_id = cls.mona.id
            cls.tarek = customer("Tarek Sami", "طارق سامي", "01000000002", 0.0)

            def sale(inv, day, customer_id, total, tax=0.0, status="completed"):
                s = Sale(invoice_number=inv, branch_id=b.id, cashier_id=u.id, customer_id=customer_id,
                         subtotal=total - tax, total_amount=total, tax_amount=tax, total_cost=total * 0.6,
                         status=status, payment_method="cash", created_at=_at(day))
                db.add(s)
                db.flush()
                db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en, medicine_name_ar=med.name_ar,
                                quantity=1, unit="box", unit_price=total - tax, unit_cost=(total - tax) * 0.6,
                                line_total=total - tax))
                db.flush()
                return s

            sale("CS-1", cls.d1, cls.mona.id, 114.0, 14.0)     # net 100
            sale("CS-2", cls.d2, cls.tarek.id, 228.0, 28.0)    # net 200
            sale("CS-3", cls.d2, None, 57.0, 7.0)              # walk-in, net 50
            refunded = sale("CS-4", cls.d2, cls.mona.id, 114.0, 14.0, status="refunded")  # net 100, refund day 3
            db.add(StockMovement(medicine_id=med.id, branch_id=b.id, movement_type="REFUND", quantity_change=1,
                                 reference_type="REFUND", reference_id=refunded.id, created_at=_at(cls.d3, 11)))
            kept = sale("CS-5", cls.d1, cls.tarek.id, 228.0, 28.0)  # net 200, 1 of 2 boxes back on day 3
            ret = SaleReturn(sale_id=kept.id, branch_id=b.id, user_id=u.id, refund_method="cash",
                             refund_amount=114.0, reason="returned", created_at=_at(cls.d3, 12))
            db.add(ret)
            db.flush()
            item = db.query(SaleItem).filter(SaleItem.sale_id == kept.id).first()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=med.id, unit="box",
                                  unit_price=114.0, quantity=1, amount=114.0))
            db.commit()
        cls.client = TestClient(app)
        cls.tok = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.tok[role] = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def report(self, date_from=None, date_to=None, role="admin"):
        r = self.client.get(f"/api/reports/sales-by-customer?date_from={date_from or self.d1}&date_to={date_to or self.end}",
                            headers={"Authorization": f"Bearer {self.tok[role]}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ledger(self, date_from, date_to):
        with SessionLocal() as db:
            lo = datetime.combine(date_from, datetime.min.time())
            hi = datetime.combine(date_to + timedelta(days=1), datetime.min.time())
            rows = sale_effects(db, lo, hi)
            return acct_totals(rows), net_figures(rows)

    def test_an_invoice_sold_before_the_window_and_refunded_inside_it_does_not_make_the_count_negative(self):
        """Issue #1195: the count was 'sold in the window minus refunded in the window', so a refund inside the
        window for an invoice sold before it subtracted one that was never added: the customer read -1 invoices
        and the period total dropped below the invoices actually sold. Revenue was always right."""
        before = self.report()
        with SessionLocal() as db:
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).first()
            old_day = self.d1 - timedelta(days=20)  # sold before the window
            s = Sale(invoice_number="CS-OLD", branch_id=b.id, cashier_id=u.id, customer_id=self.mona_id,
                     subtotal=100.0, total_amount=114.0, tax_amount=14.0, total_cost=60.0, status="refunded",
                     payment_method="cash", created_at=_at(old_day))
            db.add(s)
            db.flush()
            db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en, medicine_name_ar=med.name_ar,
                            quantity=1, unit="box", unit_price=100.0, unit_cost=60.0, line_total=100.0))
            db.flush()
            db.add(StockMovement(medicine_id=med.id, branch_id=b.id, movement_type="REFUND", quantity_change=1,
                                 reference_type="REFUND", reference_id=s.id, created_at=_at(self.d3, 13)))
            db.commit()
            sale_id = s.id
        try:
            after = self.report()
            mona = next(r for r in after["rows"] if r["name_en"] == "Mona Adel")
            self.assertGreaterEqual(mona["invoices"], 0, "an invoice refunded inside the window was never sold in it")
            self.assertEqual(mona["invoices"], next(r for r in before["rows"] if r["name_en"] == "Mona Adel")["invoices"])
            # the period total is the number of invoices actually sold in the window, unchanged
            self.assertEqual(after["totals"]["invoices"], before["totals"]["invoices"])
            self.assertTrue(all(r["invoices"] >= 0 for r in after["rows"]))
            # the money still follows the refund day: the refund lands in this window
            self.assertLess(after["totals"]["revenue"], before["totals"]["revenue"])
        finally:
            with SessionLocal() as db:
                db.query(StockMovement).filter(StockMovement.reference_type == "REFUND",
                                               StockMovement.reference_id == sale_id).delete()
                db.query(SaleItem).filter(SaleItem.sale_id == sale_id).delete()
                db.query(Sale).filter(Sale.id == sale_id).delete()
                db.commit()

    def test_revenue_per_customer_is_net_of_tax_and_of_the_period_refunds(self):
        rows = {r["name_en"]: r for r in self.report()["rows"]}
        self.assertEqual(Decimal(str(rows["Mona Adel"]["revenue"])), Decimal("100.00"))  # 100 sold, 100 refunded back
        self.assertEqual(rows["Mona Adel"]["invoices"], 1)  # the second one was refunded in full
        self.assertEqual(Decimal(str(rows["Tarek Sami"]["revenue"])), Decimal("300.00"))  # 200 + 200 - 100 returned
        self.assertEqual(rows["Tarek Sami"]["invoices"], 2)
        self.assertEqual(Decimal(str(rows["Walk-in"]["revenue"])), Decimal("50.00"))
        self.assertEqual(Decimal(str(rows["Mona Adel"]["debt_balance"])), Decimal("150.00"))

    def test_totals_equal_the_ledger_for_the_same_period(self):
        d = self.report()
        t, fig = self.ledger(self.d1, self.end)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), t["revenue"])
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("450.00"))  # 100 + 300 + 50
        self.assertEqual(d["totals"]["invoices"], fig["count"])
        self.assertEqual(d["totals"]["invoices"], 4)  # 5 invoices, one refunded in full
        self.assertEqual(round(sum(r["revenue"] for r in d["rows"]), 2), d["totals"]["revenue"])

    def test_the_same_numbers_whichever_way_the_period_is_sliced(self):
        whole = self.report()["totals"]
        days = [self.report(self.d1 + timedelta(days=i), self.d1 + timedelta(days=i))["totals"]
                for i in range((self.end - self.d1).days + 1)]
        self.assertEqual(round(sum(x["revenue"] for x in days), 2), whole["revenue"])
        # An invoice count cannot be additive across a window boundary: an invoice sold on day 1 and refunded in
        # full on day 3 counts once in day 1 and zero in day 3, while the whole window counts it zero. The count
        # belongs to the sale day, so the slices may sum to more than the whole - never to less, and never to a
        # negative row for a customer whose refund landed inside a window they did not sell in (issue #1195).
        # Revenue is additive and is asserted above; the count is pinned to the ledger instead.
        self.assertGreaterEqual(sum(x["invoices"] for x in days), whole["invoices"])
        self.assertTrue(all(x["invoices"] >= 0 for x in days), days)
        _t, fig = self.ledger(self.d1, self.end)
        self.assertEqual(whole["invoices"], fig["count"])

    def test_a_pharmacist_can_read_it_too(self):
        self.assertEqual(Decimal(str(self.report(role="pharmacist")["totals"]["revenue"])), Decimal("450.00"))

    def test_export_total_row_equals_the_api_total_with_arabic_headers(self):
        r = self.client.get(f"/api/reports/export?report_type=sales_by_customer&fmt=xlsx&lang=ar"
                            f"&date_from={self.d1}&date_to={self.end}",
                            headers={"Authorization": f"Bearer {self.tok['admin']}"})
        self.assertEqual(r.status_code, 200, r.text)
        grid = [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]
        total = next(row for row in grid if row and str(row[0]).startswith(("TOTAL", "Total", "الإجمالي")))
        self.assertEqual(Decimal(str(total[3])), Decimal(str(self.report()["totals"]["revenue"])))
        header = next([str(c) for c in row] for row in grid if row and all(c not in (None, "") for c in row) and len(row) > 1)
        for h in header:
            self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in h), h)


if __name__ == "__main__":
    unittest.main()
