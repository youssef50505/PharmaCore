"""#1202: the sales export's Profit column is the invoice's profit net of the returns made against it, so a
fully refunded line reads 0.00 and the period total ties to the ledger's profit for the same day. The
before-returns figure keeps its own column. Isolated temporary SQLite DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesprofit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, User  # noqa: E402
from app.modules.finance.accounting import sale_effects  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import header_row_index, login_headers  # noqa: E402

DAY = date(2021, 6, 7)


class SalesExportProfitNetTests(unittest.TestCase):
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

            def sale(inv, total, cost, status, at):
                s = Sale(invoice_number=inv, branch_id=br.id, cashier_id=admin.id, subtotal=total,
                         total_amount=total, total_cost=cost, status=status, created_at=at)
                db.add(s)
                db.flush()
                return s

            def line(s, qty, cost, unit="box"):
                it = SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en or "Med",
                              quantity=qty, unit=unit, unit_price=100, unit_cost=cost, line_total=qty * 100)
                db.add(it)
                db.flush()
                return it

            # A: one box, sold and returned in full the same day
            a = sale("PN-FULL", 100.0, 60, "refunded", datetime(2021, 6, 7, 9, 0))
            a_item = line(a, 1, 60)
            # B: untouched
            sale("PN-KEPT", 200.0, 120, "completed", datetime(2021, 6, 7, 10, 0))
            # C: two boxes, one of them handed back the same day
            c = sale("PN-HALF", 200.0, 100, "completed", datetime(2021, 6, 7, 11, 0))
            c_item = line(c, 2, 50)
            db.flush()

            ra = SaleReturn(sale_id=a.id, branch_id=br.id, user_id=admin.id, refund_method="cash",
                            refund_amount=100.0, created_at=datetime(2021, 6, 7, 12, 0))
            rc = SaleReturn(sale_id=c.id, branch_id=br.id, user_id=admin.id, refund_method="cash",
                            refund_amount=100.0, created_at=datetime(2021, 6, 7, 13, 0))
            db.add_all([ra, rc])
            db.flush()
            db.add_all([
                SaleReturnItem(return_id=ra.id, sale_item_id=a_item.id, medicine_id=med.id, unit="box",
                               unit_price=100, quantity=1, amount=100.0),
                SaleReturnItem(return_id=rc.id, sale_item_id=c_item.id, medicine_id=med.id, unit="box",
                               unit_price=100, quantity=1, amount=100.0),
            ])
            db.commit()
            cls.branch_id = br.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset()

    def grid(self, role="admin", lang="en"):
        r = self.c.get(f"/api/reports/export?report_type=sales&fmt=xlsx&lang={lang}"
                       f"&date_from={DAY.isoformat()}&date_to={DAY.isoformat()}", headers=self.h[role])
        self.assertEqual(r.status_code, 200, r.text)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        return rows[header_row_index(rows):]  # drop the title block above the header row

    def ledger(self, day=DAY):
        db = SessionLocal()
        try:
            rows = sale_effects(db, datetime.combine(day, datetime.min.time()),
                                datetime.combine(day + timedelta(days=1), datetime.min.time()), self.branch_id)
            gross_profit = sum((r["total"] - r["tax"] - r["cost"] for r in rows if r["sign"] > 0), start=0)
            net_profit = sum(((r["total"] - r["tax"] - r["cost"]) * r["sign"] for r in rows), start=0)
            return gross_profit, net_profit
        finally:
            db.close()

    def test_a_fully_refunded_invoice_reads_zero_profit_and_the_day_ties_to_the_ledger(self):
        rows = self.grid()
        header = rows[0]
        self.assertEqual(header[5], "Profit before returns (EGP)")
        self.assertEqual(header[6], "Profit in period (EGP)")
        self.assertEqual(header[7], "Invoice net of returns (EGP)")
        by_inv = {r[0]: r for r in rows[1:] if r and str(r[0]).startswith("PN-")}

        self.assertAlmostEqual(by_inv["PN-FULL"][5], 40.0, places=2)  # what it made when it was written
        self.assertAlmostEqual(by_inv["PN-FULL"][6], 0.0, places=2)   # and nothing after the whole line came back
        self.assertAlmostEqual(by_inv["PN-FULL"][7], 0.0, places=2)

        self.assertAlmostEqual(by_inv["PN-KEPT"][6], 80.0, places=2)  # no returns: both columns agree
        self.assertAlmostEqual(by_inv["PN-HALF"][5], 100.0, places=2)
        self.assertAlmostEqual(by_inv["PN-HALF"][6], 50.0, places=2)  # 100 gross less the 100 refunded plus its 50 cost

        total = next(r for r in rows if r and r[0] == "TOTAL")
        gross_profit, net_profit = self.ledger()
        self.assertAlmostEqual(total[5], float(gross_profit), places=2)
        self.assertAlmostEqual(total[6], float(net_profit), places=2)
        self.assertAlmostEqual(float(net_profit), 130.0, places=2)  # 0 + 80 + 50

    def test_a_return_on_another_day_ties_each_day_to_the_ledger(self):
        """The critic's repro: a box sold on one day and returned the next. The day of the sale must carry the
        invoice's profit (as the ledger does) and the day of the return must carry its reversal, even though no
        invoice was sold that day."""
        sale_day = date(2021, 7, 1)
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            late = Sale(invoice_number="PN-LATE", branch_id=self.branch_id, cashier_id=admin.id, subtotal=100,
                        total_amount=100.0, total_cost=40, status="completed",
                        created_at=datetime(2021, 7, 1, 9, 0))
            db.add(late)
            db.flush()
            item = SaleItem(sale_id=late.id, medicine_id=med.id, medicine_name_en=med.name_en or "Med",
                            quantity=1, unit="box", unit_price=100, unit_cost=40, line_total=100)
            db.add(item)
            db.flush()
            ret = SaleReturn(sale_id=late.id, branch_id=self.branch_id, user_id=admin.id, refund_method="cash",
                             refund_amount=100.0, created_at=datetime(2021, 7, 2, 10, 0))
            db.add(ret)
            db.flush()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=med.id, unit="box",
                                  unit_price=100, quantity=1, amount=100.0))
            db.commit()
        finally:
            db.close()

        def sheet(day_from, day_to):
            r = self.c.get(f"/api/reports/export?report_type=sales&fmt=xlsx&lang=en"
                           f"&date_from={day_from}&date_to={day_to}", headers=self.h["admin"])
            self.assertEqual(r.status_code, 200, r.text)
            return list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))

        def total_profit(rows):
            return float(next(r for r in rows if r and r[0] == "TOTAL")[6])

        day_one = sheet(sale_day, sale_day)
        late_row = next(r for r in day_one if r and r[0] == "PN-LATE")
        self.assertAlmostEqual(late_row[6], 60.0, places=2)              # the sale's profit, as the ledger books it
        self.assertAlmostEqual(late_row[7], 0.0, places=2)               # invoice-centric: the line came back
        self.assertAlmostEqual(total_profit(day_one), float(self.ledger(sale_day)[1]), places=2)

        day_two = sheet(sale_day + timedelta(days=1), sale_day + timedelta(days=1))
        self.assertAlmostEqual(total_profit(day_two), float(self.ledger(sale_day + timedelta(days=1))[1]), places=2)
        self.assertAlmostEqual(total_profit(day_two), -60.0, places=2)   # the reversal lands on the return day
        earlier = next(r for r in day_two if r and str(r[0]).startswith("Returns on invoices outside this period"))
        self.assertAlmostEqual(earlier[6], -60.0, places=2)
        # it is a component of the total, not a second subtraction: it sits above the total row
        self.assertLess(day_two.index(earlier), next(i for i, r in enumerate(day_two) if r and r[0] == "TOTAL"))

        both = sheet(sale_day, sale_day + timedelta(days=1))
        self.assertAlmostEqual(total_profit(both), 0.0, places=2)        # over the period they cancel out

    def test_arabic_header_and_a_pharmacist_sees_neither_profit_column(self):
        ar = self.grid(lang="ar")
        self.assertIn("الربح قبل المرتجعات (ج.م)", ar[0])
        ph = self.grid(role="pharm")
        self.assertFalse(any("Profit" in str(h) for h in ph[0]))
        self.assertIn("Invoice net of returns (EGP)", ph[0])
        self.assertEqual(len(ph[0]), 7)
        by_inv = {r[0]: r for r in ph[1:] if r and str(r[0]).startswith("PN-")}
        self.assertAlmostEqual(by_inv["PN-FULL"][5], 0.0, places=2)  # Net of returns still lands at 0.00


if __name__ == "__main__":
    unittest.main()
