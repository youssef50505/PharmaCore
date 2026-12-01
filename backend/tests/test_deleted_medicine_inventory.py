"""Deleting a medicine removes it from the inventory page (batch list, search, stock valuation, expiry discounts).
The delete is a soft one: batches, movements and sales history stay in the database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delmed_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'delmed.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from test_inventory_page_matrix import Api  # noqa: E402


class DeletedMedicineInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.api = Api(cls.client)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def dashboard_cost_value(self):
        r = self.api.call("admin", "GET", "/api/dashboard/summary")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["kpis"]["inventory_value_cost"]

    def test_deleted_medicine_leaves_the_inventory_page_but_keeps_its_history(self):
        a = self.api
        keep = a.medicine("Keep Zed")
        gone = a.medicine("Gone Zed")
        a.batch(keep, quantity=3)
        gone_batch = a.batch(gone, quantity=7, purchase_price=10.0)
        before = a.overview(batch_search="Zed")
        self.assertEqual(before["batches_total"], 2)
        units_before = a.overview()["valuation"]["total_active_units"]

        cost_before = self.dashboard_cost_value()
        self.assertEqual(cost_before, before_val := a.overview()["valuation"]["cost_value"])
        r = a.call("admin", "DELETE", f"/api/medicines/{gone}")
        self.assertEqual(r.status_code, 200, r.text)

        after = a.overview(batch_search="Zed")
        self.assertEqual(after["batches_total"], 1)
        self.assertEqual({b["medicine_id"] for b in after["batches"]}, {keep})
        self.assertEqual(a.overview(batch_status="active", batch_search="Gone Zed")["batches_total"], 0)
        self.assertEqual(a.overview()["valuation"]["total_active_units"], units_before - 7)
        self.assertEqual(round(cost_before - self.dashboard_cost_value(), 2), 70.0)
        self.assertEqual(
            a.overview()["valuation"]["cost_value"], self.dashboard_cost_value(),
            "the inventory page and the dashboard card must agree on the stock value",
        )

        # The rows are still there for history and reports.
        db = SessionLocal()
        try:
            self.assertEqual(db.query(MedicineBatch).filter(MedicineBatch.id == gone_batch).first().quantity, 7)
        finally:
            db.close()

    def test_deleted_medicine_is_not_offered_an_expiry_discount(self):
        a = self.api
        from app.core import clock
        soon = (clock.today() + timedelta(days=10)).isoformat()
        mid = a.medicine("Soon Zed")
        a.batch(mid, quantity=5, expiry=soon)
        r = a.call("admin", "GET", "/api/inventory/expiry-discounts", days=30)
        self.assertIn(mid, {row["medicine_id"] for row in r.json()["rows"]})
        a.call("admin", "DELETE", f"/api/medicines/{mid}")
        r = a.call("admin", "GET", "/api/inventory/expiry-discounts", days=30)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(mid, {row["medicine_id"] for row in r.json()["rows"]})


if __name__ == "__main__":
    unittest.main()
