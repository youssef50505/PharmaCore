"""Dashboard performance guards: the work of one summary request must not grow with the whole catalogue."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.analytics.reports_service import _tablets_per_box  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DashboardPerfTests(unittest.TestCase):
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
            cls.sold = db.query(Medicine).order_by(Medicine.id).first()
            cls.sold.strips_per_box, cls.sold.tablets_per_strip = 2, 10
            for n in range(1200):  # a big catalogue nobody bought from
                db.add(Medicine(name_en=f"Bulk {n}", name_ar=f"دواء {n}", barcode=f"PERF{n:07d}", category="X", purchase_price=1,
                                selling_price=2, min_stock=1, strips_per_box=3, tablets_per_strip=10, is_active=True))
            noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            s = Sale(invoice_number="PF-1", branch_id=br.id, cashier_id=admin.id, subtotal=0, tax_amount=0, total_amount=100,
                     total_cost=0, status="completed", created_at=noon - timedelta(minutes=1))
            db.add(s)
            db.flush()
            db.add(SaleItem(sale_id=s.id, medicine_id=cls.sold.id, medicine_name_en="M", medicine_name_ar="د", quantity=2,
                            unit_price=50, unit_cost=0, line_total=100, unit="box"))
            db.commit()
            cls.sold_id = cls.sold.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_tablets_per_box_reads_only_the_asked_medicines(self):
        db = SessionLocal()
        try:
            got = _tablets_per_box(db, [self.sold_id, None])
            self.assertEqual(got, {self.sold_id: 20})
            self.assertEqual(_tablets_per_box(db, []), {})
            self.assertGreater(len(_tablets_per_box(db)), 1000)  # no ids = the whole catalogue, as before
            many = list(range(1, 1301))  # more ids than one IN list takes: chunked, still correct
            self.assertEqual(set(_tablets_per_box(db, many)), {m for (m,) in db.query(Medicine.id).filter(Medicine.id <= 1300)})
        finally:
            db.close()

    def test_summary_does_not_load_the_catalogue(self):
        rows_loaded = []

        def on_exec(conn, cur, stmt, params, ctx, many):
            if "FROM medicines" in stmt and "medicines.strips_per_box" in stmt and "medicine_batches" not in stmt:
                rows_loaded.append(stmt)

        event.listen(engine, "before_cursor_execute", on_exec)
        try:
            r = self.c.get("/api/dashboard/summary?period=daily", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", on_exec)
        self.assertEqual(r.status_code, 200)
        best = r.json()["best_sellers"]
        self.assertEqual(len(best), 1)
        self.assertEqual((best[0]["units_sold"], best[0]["unit"]), (40, "tablet"))  # 2 boxes of 20 tablets
        # the per-medicine pack sizes are asked with an id list, never as a full scan
        self.assertTrue(all(" IN (" in s or "IN (?" in s for s in rows_loaded), rows_loaded)

    def test_summary_query_count_is_flat(self):
        n = []

        def on_exec(conn, cur, stmt, params, ctx, many):
            n.append(1)

        event.listen(engine, "before_cursor_execute", on_exec)
        try:
            r = self.c.get("/api/dashboard/summary?period=monthly", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", on_exec)
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(n), 45, f"{len(n)} queries for one dashboard load")


if __name__ == "__main__":
    unittest.main()
