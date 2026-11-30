"""Dashboard edge cases: empty data, bad input, day boundaries, expiry boundaries and a large number of sales."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'edge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, SaleItem, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _login(c):
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _wipe_stock_and_sales(db):
    """Remove every row that points at a medicine or a sale, so the pharmacy is empty but the admin can log in."""
    from sqlalchemy import text
    keep = {"users", "branches", "settings", "roles"}
    is_sqlite = db.bind.dialect.name == "sqlite"
    db.execute(text("PRAGMA foreign_keys=OFF" if is_sqlite else "SET session_replication_role = replica"))
    try:
        for t in reversed(Base.metadata.sorted_tables):
            if t.name not in keep and any(c.name in ("medicine_id", "sale_id") for c in t.columns) or t.name in ("sales", "medicines"):
                db.execute(t.delete())
        db.commit()
    finally:
        db.execute(text("PRAGMA foreign_keys=ON" if is_sqlite else "SET session_replication_role = DEFAULT"))
        db.commit()


class DashboardEmptyAndBadInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            _wipe_stock_and_sales(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = _login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_empty_pharmacy_returns_zeros_for_every_period(self):
        for period in ("daily", "weekly", "monthly"):
            r = self.c.get(f"/api/dashboard/summary?period={period}", headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
            d = r.json()
            k = d["kpis"]
            for key in ("total_sales_today", "total_profit_today", "transactions_today", "total_medicines",
                        "total_stock_units", "inventory_value_cost", "low_stock_count", "expired_batches_count",
                        "near_expiry_batches_count"):
                self.assertEqual(k[key], 0, (period, key))
            self.assertEqual(d["best_sellers"], [])
            self.assertEqual(d["recent_transactions"], [])
            self.assertEqual(len(d["sales_chart"]), {"daily": 14, "weekly": 6, "monthly": 6}[period])
            self.assertTrue(all(row["sales"] == 0 and row["transactions"] == 0 for row in d["sales_chart"]))

    def test_bad_period_and_branch_are_client_errors(self):
        self.assertEqual(self.c.get("/api/dashboard/summary?period=yearly", headers=self.h).status_code, 422)
        self.assertEqual(self.c.get("/api/dashboard/summary?period=", headers=self.h).status_code, 422)
        self.assertEqual(self.c.get("/api/dashboard/summary?branch_id=abc", headers=self.h).status_code, 422)
        for bad in ("0", "-1", "999999", str(2 ** 31), str(2 ** 63), str(10 ** 30)):
            r = self.c.get(f"/api/dashboard/summary?branch_id={bad}", headers=self.h)
            self.assertEqual(r.status_code, 404, (bad, r.status_code, r.text[:200]))

    def test_requires_login(self):
        self.assertEqual(self.c.get("/api/dashboard/summary").status_code, 401)


class DashboardBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            _wipe_stock_and_sales(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            cls.br_id = br.id
            today = clock.today()
            midnight = datetime.combine(today, datetime.min.time())
            n = [0]

            def sale(when, total):
                n[0] += 1
                db.add(Sale(invoice_number=f"E-{n[0]}", branch_id=br.id, cashier_id=admin.id, subtotal=total, tax_amount=0,
                            total_amount=total, total_cost=0, status="completed", created_at=when))

            sale(midnight, 10)                                   # first instant of today: counts today
            sale(midnight - timedelta(seconds=1), 100)           # last second of yesterday: not today (whole seconds: newer SQLite date() rounds sub-millisecond times up to the next day)
            sale(midnight + timedelta(days=1), 1000)             # first instant of tomorrow: not in the window at all
            sale(midnight + timedelta(hours=23, minutes=59, seconds=59), 1)  # last second of today
            meds = [Medicine(name_en=f"Edge {i}", name_ar=f"حافة {i}", barcode=f"EDGE-{i}", purchase_price=2, selling_price=3)
                    for i in range(5)]
            db.add_all(meds)
            db.flush()
            cls.med_ids = [m.id for m in meds]
            for m in meds:
                m.is_active = True
                m.min_stock = 0
            meds[3].min_stock = None  # no minimum set: never "low"

            def batch(m, days, qty, status="active"):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=br.id, batch_number=f"B{m.id}-{days}", quantity=qty,
                                     purchase_price=2, selling_price=3, expiry_date=today + timedelta(days=days), status=status))

            batch(meds[0], 0, 5)      # expires today: expired, not sellable
            batch(meds[1], 1, 5)      # tomorrow: sellable, near expiry
            batch(meds[2], 60, 5)     # exactly 60 days: near expiry
            batch(meds[4], 61, 5)     # 61 days: healthy
            batch(meds[3], -3, 5)     # already expired, no min stock
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = _login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_day_boundaries(self):
        d = self.c.get("/api/dashboard/summary?period=daily", headers=self.h).json()
        self.assertEqual(d["kpis"]["total_sales_today"], 11.0)
        self.assertEqual(d["kpis"]["transactions_today"], 2)
        chart = d["sales_chart"]
        self.assertEqual(chart[-1]["sales"], 11.0, chart[-3:])
        self.assertEqual(chart[-2]["sales"], 100.0)
        self.assertEqual(sum(r["sales"] for r in chart), 111.0)  # tomorrow's sale is in no bucket

    def test_weekly_and_monthly_charts_hold_the_same_total(self):
        for period in ("weekly", "monthly"):
            d = self.c.get(f"/api/dashboard/summary?period={period}", headers=self.h).json()
            self.assertEqual(sum(r["sales"] for r in d["sales_chart"]), 111.0, period)

    def test_expiry_boundaries(self):
        k = self.c.get("/api/dashboard/summary", headers=self.h).json()["kpis"]
        self.assertEqual(k["expired_batches_count"], 2)       # today and -3 days
        self.assertEqual(k["near_expiry_batches_count"], 2)   # +1 and +60, not +61
        self.assertEqual(k["total_stock_units"], 15)          # +1, +60, +61 are sellable

    def test_medicine_without_min_stock_is_not_low(self):
        d = self.c.get("/api/dashboard/summary", headers=self.h).json()
        low_ids = {a["id"] for a in d["low_stock_alerts"]}
        self.assertNotIn(self.med_ids[3], low_ids)

    def test_branch_filter_excludes_other_branches(self):
        d = self.c.get(f"/api/dashboard/summary?branch_id={self.br_id}", headers=self.h).json()
        self.assertEqual(d["kpis"]["total_sales_today"], 11.0)


class DashboardRefundDayTests(unittest.TestCase):
    """A refund comes off the day it is made, not the day of the sale; a refund and its sale on different days
    must not make the chart or the cards drift apart."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            _wipe_stock_and_sales(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = Medicine(name_en="R", name_ar="ر", barcode="EDGE-R", purchase_price=1, selling_price=2)
            db.add(med)
            db.flush()
            midnight = datetime.combine(clock.today(), datetime.min.time())
            s = Sale(invoice_number="R-1", branch_id=br.id, cashier_id=admin.id, subtotal=50, tax_amount=0, total_amount=50,
                     total_cost=0, status="refunded", created_at=midnight - timedelta(hours=1))
            db.add(s)
            db.flush()
            db.add(StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="IN", quantity_change=1,
                                 reference_type="REFUND", reference_id=s.id, created_at=midnight + timedelta(minutes=5)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = _login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_refund_is_taken_off_the_refund_day_and_the_chart_agrees_with_the_cards(self):
        d = self.c.get("/api/dashboard/summary?period=daily", headers=self.h).json()
        self.assertEqual(d["kpis"]["total_sales_today"], -50.0)
        self.assertEqual(d["kpis"]["transactions_today"], 0)  # never below zero
        self.assertEqual(d["sales_chart"][-1]["sales"], -50.0)
        self.assertEqual(d["sales_chart"][-2]["sales"], 50.0)
        self.assertEqual(d["recent_transactions"], [])  # a refunded invoice is not a completed sale


class DashboardManySalesTests(unittest.TestCase):
    N = 3000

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
            noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            db.bulk_save_objects([
                Sale(invoice_number=f"M-{i}", branch_id=br.id, cashier_id=admin.id, subtotal=0.1, tax_amount=0,
                     total_amount=0.1, total_cost=0, status="completed", created_at=noon - timedelta(minutes=i % 600))
                for i in range(cls.N)
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = _login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_many_small_sales_sum_without_float_drift_and_lists_stay_short(self):
        d = self.c.get("/api/dashboard/summary?period=daily", headers=self.h).json()
        self.assertEqual(d["kpis"]["transactions_today"], self.N)
        self.assertEqual(d["kpis"]["total_sales_today"], 300.0)
        self.assertEqual(len(d["recent_transactions"]), 8)
        self.assertLessEqual(len(d["best_sellers"]), 7)
        self.assertLessEqual(len(d["low_stock_alerts"]), 8)
        self.assertLessEqual(len(d["near_expiry_alerts"]), 6)


if __name__ == "__main__":
    unittest.main()
