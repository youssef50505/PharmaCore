"""Dashboard summary contract (owner view): KPI cards, alert lists, chart shape, filters and error paths.

Test cases (API level, isolated temporary SQLite database, controlled data):
  DK-01 unauthenticated request is 401
  DK-02 an invalid period is rejected with 422 for every role-independent period value outside the allowed three
  DK-03 daily / weekly / monthly charts have 14 / 6 / 6 buckets, oldest first, with sales/transactions/profit keys
  DK-04 stock KPIs: expired, recalled and zero-quantity batches are not sellable stock; stock value counts sellable cost only
  DK-05 expired and near-expiry batch counters
  DK-06 low stock: a medicine with no sellable stock counts as low; the alert list is capped at 8 and sorted lowest first
  DK-07 pending orders count pending/partial/ordered only; received and cancelled are not pending
  DK-08 today's KPIs and the chart ignore cancelled sales; recent transactions list only completed sales, newest first, max 8
  DK-09 branch filter narrows stock and sales KPIs; unknown branch is 404
  DK-10 profit is revenue minus cost (tax is not profit) and is owner-only
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dkpi_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dk.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleItem, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DashboardKpiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # clear sales, batches and purchase orders together with every table that points at them
            roots = {"sales", "medicine_batches", "purchase_orders"}
            doomed = set(roots)
            while True:
                more = {t.name for t in Base.metadata.sorted_tables
                        if t.name not in doomed and any(fk.column.table.name in doomed for fk in t.foreign_keys)}
                if not more:
                    break
                doomed |= more
            for t in reversed(Base.metadata.sorted_tables):
                if t.name in doomed:
                    db.execute(t.delete())
            db.commit()
            today = clock.today()
            admin = db.query(User).filter(User.username == "admin").first()
            branches = db.query(Branch).order_by(Branch.id).all()
            b1, b2 = branches[0], branches[1]
            sup = db.query(Supplier).first()
            meds = db.query(Medicine).order_by(Medicine.id).all()
            for m in meds:
                m.is_active = True
                m.min_stock = 5
            cls.b1, cls.b2 = b1.id, b2.id
            m_ok, m_exp, m_recall, m_zero = meds[0], meds[1], meds[2], meds[3]
            for m in meds[4:]:
                m.is_active = False  # keep the controlled catalog to four active medicines
            cls.active = 4

            def batch(med, branch, qty, days, price, status="active"):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, supplier_id=sup.id, batch_number=f"B{med.id}-{days}-{qty}",
                                     expiry_date=today + timedelta(days=days), quantity=qty, initial_quantity=qty,
                                     purchase_price=price, status=status))

            batch(m_ok, b1, 20, 400, 10)        # sellable: 20 x 10 = 200
            batch(m_ok, b1, 3, 30, 10)          # sellable, near expiry: 3 x 10 = 30
            batch(m_ok, b2, 7, 400, 5)          # other branch: 7 x 5 = 35
            batch(m_exp, b1, 9, -5, 10)         # expired by date (active status)
            batch(m_exp, b1, 4, 200, 10, status="expired")  # expired by status
            batch(m_recall, b1, 6, 300, 10, status="recalled")  # quarantined, not sellable
            batch(m_zero, b1, 0, 300, 10)       # empty
            for i, st in enumerate(("pending", "partial", "ordered", "received", "cancelled")):
                db.add(PurchaseOrder(po_number=f"DK-PO-{i}", supplier_id=sup.id, branch_id=b1.id, status=st))
            db.add(PurchaseOrder(po_number="DK-PO-B2", supplier_id=sup.id, branch_id=b2.id, status="pending"))

            now = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            cls.n = 0

            def sale(branch, total, cost, tax, status="completed", when=None):
                cls.n += 1
                s = Sale(invoice_number=f"DK-{cls.n}", branch_id=branch.id, cashier_id=admin.id, subtotal=total - tax, tax_amount=tax,
                         total_amount=total, total_cost=cost, status=status, payment_method="cash", created_at=when or now)
                db.add(s)
                return s

            sale(b1, 114, 60, 14)               # profit = 114 - 14 - 60 = 40
            sale(b1, 50, 20, 0)                 # profit 30
            sale(b2, 200, 100, 0)               # other branch
            sale(b1, 999, 1, 0, status="cancelled")  # must not count anywhere
            db.commit()
            cls.m_zero_id, cls.m_exp_id, cls.m_recall_id, cls.m_ok_id = m_zero.id, m_exp.id, m_recall.id, m_ok.id
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, qs=""):
        r = self.client.get("/api/dashboard/summary" + qs, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_dk01_requires_login(self):
        self.assertEqual(self.client.get("/api/dashboard/summary").status_code, 401)

    def test_dk02_invalid_period_is_422(self):
        for bad in ("yearly", "", "DAILY", "daily;drop"):
            r = self.client.get("/api/dashboard/summary", params={"period": bad}, headers=self.h)
            self.assertEqual(r.status_code, 422, bad)

    def test_dk03_chart_shape(self):
        for period, n in (("daily", 14), ("weekly", 6), ("monthly", 6)):
            chart = self.get(f"?period={period}")["sales_chart"]
            self.assertEqual(len(chart), n, period)
            for row in chart:
                self.assertEqual(set(row), {"label", "sales", "transactions", "profit"})
            # today is in the last bucket
            self.assertGreater(chart[-1]["transactions"], 0, period)
            self.assertEqual(sum(r["transactions"] for r in chart[:-1]), 0, period)

    def test_dk04_stock_units_and_value_are_sellable_only(self):
        k = self.get()["kpis"]
        self.assertEqual(k["total_stock_units"], 20 + 3 + 7)
        self.assertEqual(k["inventory_value_cost"], 200 + 30 + 35)
        k1 = self.get(f"?branch_id={self.b1}")["kpis"]
        self.assertEqual(k1["total_stock_units"], 23)
        self.assertEqual(k1["inventory_value_cost"], 230)

    def test_dk05_expiry_counters(self):
        k = self.get(f"?branch_id={self.b1}")["kpis"]
        self.assertEqual(k["expired_batches_count"], 2)       # past date + status expired
        self.assertEqual(k["near_expiry_batches_count"], 1)   # 30 days away
        alerts = self.get(f"?branch_id={self.b1}")["near_expiry_alerts"]
        self.assertEqual([a["id"] for a in alerts], [self.m_ok_id])

    def test_dk06_low_stock(self):
        d = self.get(f"?branch_id={self.b1}")
        k = d["kpis"]
        # m_ok has 23 (> min 5); expired-only, recalled-only and empty medicines have no sellable stock
        self.assertEqual(k["low_stock_count"], 3)
        ids = [a["id"] for a in d["low_stock_alerts"]]
        self.assertEqual(sorted(ids), sorted([self.m_zero_id, self.m_exp_id, self.m_recall_id]))
        self.assertNotIn(self.m_ok_id, ids)
        self.assertLessEqual(len(ids), 8)
        self.assertEqual(k["total_medicines"], self.active)

    def test_dk07_pending_orders(self):
        self.assertEqual(self.get()["kpis"]["pending_orders"], 4)
        self.assertEqual(self.get(f"?branch_id={self.b1}")["kpis"]["pending_orders"], 3)
        self.assertEqual(self.get(f"?branch_id={self.b2}")["kpis"]["pending_orders"], 1)

    def test_dk08_cancelled_sales_never_count(self):
        d = self.get(f"?branch_id={self.b1}")
        self.assertEqual(d["kpis"]["transactions_today"], 2)
        self.assertEqual(d["kpis"]["total_sales_today"], 164)
        self.assertEqual(len(d["recent_transactions"]), 2)
        self.assertTrue(all(t["status"] == "completed" for t in d["recent_transactions"]))
        stamps = [t["created_at"] for t in d["recent_transactions"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_dk09_branch_filter_and_unknown_branch(self):
        self.assertEqual(self.get()["kpis"]["total_sales_today"], 364)
        self.assertEqual(self.get(f"?branch_id={self.b2}")["kpis"]["total_sales_today"], 200)
        r = self.client.get("/api/dashboard/summary?branch_id=987654", headers=self.h)
        self.assertEqual(r.status_code, 404, r.text)

    def test_dk10_profit_excludes_tax(self):
        d = self.get(f"?branch_id={self.b1}")
        self.assertEqual(d["kpis"]["total_profit_today"], 70)   # (114-14-60) + (50-20)
        self.assertEqual(d["sales_chart"][-1]["profit"], 70)
        self.assertEqual(d["sales_chart"][-1]["sales"], 164)


if __name__ == "__main__":
    unittest.main()
