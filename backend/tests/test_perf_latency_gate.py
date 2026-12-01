"""CI Performance Latency Regression Gate (closes traceability gap G-04 / NFR-01).

Seeds a 1,500-medicine / 3,000-batch / 400-sale SQLite WAL database in ~1s and verifies
hot pharmacy endpoints stay fast and bounded without full-catalog scans.
"""
import os
import sys
import tempfile
import statistics
import time
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_perf_gate_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'perf_gate.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import insert, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PerfLatencyGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            branches = [b.id for b in db.query(Branch).order_by(Branch.id).limit(2).all()]
            admin = db.query(User).filter(User.username == "admin").first()
            cls.branch_id = branches[0]
            cls.admin_id = admin.id
            max_med_id = db.execute(text("SELECT COALESCE(MAX(id), 0) FROM medicines")).scalar() or 0

        now = clock.now()
        today = clock.today()
        n_meds = 1500
        med_rows = [
            {
                "name_en": f"GateMed {i:04d}",
                "name_ar": f"دواء قياس {i:04d}",
                "active_ingredient": "Paracetamol" if i < 12 else f"Compound_{i % 300}",
                "strength": "500 mg",
                "barcode": f"62288{i:08d}",
                "category": f"Cat_{i % 25}",
                "purchase_price": 20.0 + (i % 40),
                "selling_price": 30.0 + (i % 50),
                "min_stock": 10,
                "strips_per_box": 2,
                "tablets_per_strip": 10,
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
            for i in range(n_meds)
        ]
        with engine.begin() as conn:
            conn.execute(insert(Medicine.__table__), med_rows)
            cls.first_perf_med_id = max_med_id + 1
            batch_rows = [
                {
                    "medicine_id": cls.first_perf_med_id + i,
                    "branch_id": b,
                    "batch_number": f"PG-{i}-{b}",
                    "expiry_date": today + timedelta(days=90 + (i % 400)),
                    "quantity": 25,
                    "loose_units": 0,
                    "initial_quantity": 25,
                    "purchase_price": 20.0,
                    "selling_price": 30.0,
                    "status": "active",
                    "created_at": now,
                }
                for i in range(n_meds)
                for b in branches
            ]
            conn.execute(insert(MedicineBatch.__table__), batch_rows)
            sale_rows = [
                {
                    "invoice_number": f"PG-INV-{s:04d}",
                    "branch_id": cls.branch_id,
                    "cashier_id": cls.admin_id,
                    "subtotal": 60.0,
                    "total_amount": 60.0,
                    "total_cost": 40.0,
                    "amount_paid": 60.0,
                    "payment_method": "cash",
                    "status": "completed",
                    "created_at": now - timedelta(hours=s % 720),
                }
                for s in range(400)
            ]
            conn.execute(insert(Sale.__table__), sale_rows)
            conn.execute(text("ANALYZE"))

        cls.client = TestClient(app)
        login = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        cls.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        shift_res = cls.client.post(
            "/api/shifts/open",
            json={"branch_id": cls.branch_id, "opening_cash": 500},
            headers=cls.headers,
        )
        assert shift_res.status_code == 200, shift_res.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _median_ms(self, fn, runs: int = 3) -> float:
        samples = []
        for _ in range(runs):
            t0 = time.perf_counter()
            r = fn()
            dt = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(r.status_code, 200, r.text)
            samples.append(dt)
        return statistics.median(samples)

    def _best_ms(self, fn, runs: int = 3) -> float:
        best = float("inf")
        for _ in range(runs):
            t0 = time.perf_counter()
            r = fn()
            dt = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(r.status_code, 200, r.text)
            best = min(best, dt)
        return best

    def test_hot_endpoints_stay_within_ci_latency_budget(self):
        search_ms = self._best_ms(
            lambda: self.client.get("/api/medicines?search=GateMed+0500&limit=50", headers=self.headers)
        )
        self.assertLess(search_ms, 250.0, f"Medicine search regressed: {search_ms:.1f}ms")

        alt_ms = self._best_ms(
            lambda: self.client.get(f"/api/clinical/alternatives/{self.first_perf_med_id}", headers=self.headers)
        )
        self.assertLess(alt_ms, 250.0, f"Clinical alternatives regressed: {alt_ms:.1f}ms")

        dash_ms = self._best_ms(
            lambda: self.client.get("/api/dashboard/summary", headers=self.headers)
        )
        self.assertLess(dash_ms, 400.0, f"Dashboard summary regressed: {dash_ms:.1f}ms")

        # Median of 3: a shared CI runner can spike one run (502ms over a 500ms budget cost a green
        # run once), while a real regression slows at least 2 of the 3 runs and still fails.
        checkout_ms = self._median_ms(
            lambda: self.client.post(
                "/api/sales",
                json={
                    "branch_id": self.branch_id,
                    "items": [{"medicine_id": self.first_perf_med_id, "quantity": 1, "unit": "box"}],
                    "payment_method": "cash",
                    "amount_paid": 100.0,
                },
                headers=self.headers,
            )
        )
        self.assertLess(checkout_ms, 500.0, f"POS checkout regressed: {checkout_ms:.1f}ms")


if __name__ == "__main__":
    unittest.main()
