"""Medicines list/search, inventory overview and customers search at 50k rows: the page stays bounded, the query count
does not grow with the page size, and the total still comes back. Isolated temporary SQLite database.

The latency lines are printed (pytest -s) and only checked against a very loose ceiling, so a slow CI box does not flake.
"""
import os
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_catperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cat.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, func, insert  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N_MEDS = 50_000
N_CUSTOMERS = 50_000
CEILING_S = 5.0  # far above what a page costs; only catches a full-table serialize


class CatalogSearchScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.base_meds = db.query(func.count(Medicine.id)).scalar()
            cls.base_customers = db.query(func.count(Customer.id)).scalar()
            first = (db.query(func.coalesce(func.max(Medicine.id), 0)).scalar() or 0) + 1
        now, today = clock.now(), clock.today()
        meds = [{
            "name_en": f"Scale Med {i:06d}", "name_ar": f"دواء {i:06d}", "brand_name": "", "active_ingredient": f"ingredient {i % 500}",
            "barcode": f"SC{i:09d}", "category": f"Cat{i % 40}", "manufacturer": "M", "dosage_form": "Tablet", "strength": "500mg",
            "package_size": "10", "purchase_price": 5 + i % 50, "selling_price": 8 + i % 80, "min_stock": 15, "storage_requirements": "",
            "image_url": "", "requires_prescription": False, "strips_per_box": 1, "tablets_per_strip": 10, "is_active": True,
            "created_at": now, "updated_at": now,
        } for i in range(N_MEDS)]
        batches = [{
            "medicine_id": first + i, "branch_id": cls.branch_id, "batch_number": f"SB{i}", "expiry_date": today + timedelta(days=100 + i % 500),
            "quantity": 10 + i % 100, "loose_units": 0, "initial_quantity": 200, "purchase_price": 5, "status": "active", "created_at": now,
        } for i in range(N_MEDS)]
        custs = [{
            "name_en": f"Scale Customer {i:06d}", "name_ar": f"عميل {i:06d}", "phone": f"01{i:09d}", "email": "", "address": f"شارع {i % 900}",
            "allergies": "", "chronic_conditions": "", "notes": "", "loyalty_points": 0, "debt_balance": 0, "is_active": True, "created_at": now,
        } for i in range(N_CUSTOMERS)]
        with engine.begin() as conn:
            for k in range(0, N_MEDS, 5000):
                conn.execute(insert(Medicine.__table__), meds[k:k + 5000])
                conn.execute(insert(MedicineBatch.__table__), batches[k:k + 5000])
            for k in range(0, N_CUSTOMERS, 5000):
                conn.execute(insert(Customer.__table__), custs[k:k + 5000])
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _timed(self, path):
        """(response, query count, seconds) for one GET."""
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            t = time.perf_counter()
            r = self.c.get(path, headers=self.h)
            dt = time.perf_counter() - t
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text[:200])
        return r, n["v"], dt

    def _report(self, label, dt):
        print(f"[catalog-scale] {label}: {dt * 1000:.0f} ms")
        self.assertLess(dt, CEILING_S, f"{label} took {dt:.2f}s")

    def test_TC_CAT_PERF_01_medicines_page_is_bounded_and_total_is_full(self):
        r, _, dt = self._timed("/api/medicines?limit=100")
        self.assertEqual(len(r.json()), 100)
        self.assertEqual(int(r.headers["X-Total-Count"]), self.base_meds + N_MEDS)
        self._report("medicines page 100 of 50k", dt)
        r, _, dt = self._timed("/api/medicines?limit=500&offset=40000")
        self.assertEqual(len(r.json()), 500)
        self._report("medicines page 500 at offset 40000", dt)
        r, _, _ = self._timed("/api/medicines")
        self.assertEqual(len(r.json()), 100, "no limit must fall back to the default page, not the whole catalogue")

    def test_TC_CAT_PERF_02_medicines_query_count_is_flat_in_page_size(self):
        _, c_small, _ = self._timed("/api/medicines?limit=5")
        _, c_big, _ = self._timed("/api/medicines?limit=500")
        self.assertEqual(c_small, c_big, f"medicines list queries grew with the page: {c_small} vs {c_big}")

    def test_TC_CAT_PERF_03_medicines_search_is_bounded(self):
        r, _, dt = self._timed("/api/medicines?search=Scale%20Med%2004&limit=50")
        self.assertEqual(len(r.json()), 50)
        self.assertEqual(int(r.headers["X-Total-Count"]), 10_000)
        self._report("medicines name search (10k matches)", dt)
        r, _, dt = self._timed("/api/medicines?search=SC000012345")
        self.assertEqual([m["barcode"] for m in r.json()], ["SC000012345"])
        self._report("medicines barcode search (1 match)", dt)
        r, _, dt = self._timed("/api/medicines?search=zzz-no-such-medicine")
        self.assertEqual((r.json(), int(r.headers["X-Total-Count"])), ([], 0))
        self._report("medicines search with no match", dt)

    def test_TC_CAT_PERF_04_medicines_search_query_count_is_flat(self):
        _, c_small, _ = self._timed("/api/medicines?search=Scale&limit=5")
        _, c_big, _ = self._timed("/api/medicines?search=Scale&limit=500")
        self.assertEqual(c_small, c_big, f"medicines search queries grew with the page: {c_small} vs {c_big}")

    def test_TC_CAT_PERF_05_inventory_overview_batch_page_is_bounded(self):
        r, c_small, _ = self._timed("/api/inventory/overview?batch_limit=5")
        r2, c_big, dt = self._timed("/api/inventory/overview?batch_limit=500")
        batches = r2.json()["batches"]
        self.assertEqual(len(r.json()["batches"]), 5)
        self.assertGreaterEqual(r2.json()["batches_total"], N_MEDS)
        self.assertLessEqual(len(batches), 500)
        self.assertEqual(c_small, c_big, f"inventory overview queries grew with the batch page: {c_small} vs {c_big}")
        self._report("inventory overview, batch page 500", dt)

    def test_TC_CAT_PERF_06_customers_search_is_bounded(self):
        r, _, dt = self._timed("/api/customers?limit=100")
        self.assertEqual(len(r.json()), 100)
        self._report("customers page 100 of 50k", dt)
        r, _, dt = self._timed("/api/customers?search=01000012345")
        self.assertEqual([c["phone"] for c in r.json()], ["01000012345"])
        self._report("customers phone search (1 match)", dt)
        r, _, dt = self._timed("/api/customers?search=%D8%B9%D9%85%D9%8A%D9%84%20000&limit=50")
        self.assertEqual(len(r.json()), 50)
        self._report("customers Arabic name search", dt)
        r, _, _ = self._timed("/api/customers")
        self.assertLessEqual(len(r.json()), 500, "no limit must not return the whole customer table")

    def test_TC_CAT_PERF_07_customers_query_count_is_flat(self):
        _, c_small, _ = self._timed("/api/customers?search=Scale&limit=5")
        _, c_big, _ = self._timed("/api/customers?search=Scale&limit=200")
        self.assertEqual(c_small, c_big, f"customers search queries grew with the page: {c_small} vs {c_big}")


if __name__ == "__main__":
    unittest.main()
