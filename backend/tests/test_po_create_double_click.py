"""A double-clicked purchase order creates one order; a different quantity is a new order."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_podup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PoCreateDoubleClickTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            self.sid = db.query(Supplier).order_by(Supplier.id).first().id
            self.mid = db.query(Medicine).order_by(Medicine.id).first().id
        self.c = TestClient(app)
        t = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        self.h = {"Authorization": "Bearer " + t}

    def count(self):
        with SessionLocal() as db:
            return db.query(PurchaseOrder).count()

    def make(self, qty):
        return self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.sid, "branch_id": 1, "items": [{"medicine_id": self.mid, "quantity_ordered": qty, "unit_cost": 2.5}]})

    def test_double_click_makes_one_order(self):
        n0 = self.count()
        a, b = self.make(5), self.make(5)
        self.assertEqual((a.status_code, b.status_code), (200, 200), (a.text, b.text))
        self.assertEqual(a.json(), b.json())
        self.assertEqual(self.count(), n0 + 1)

    def test_a_different_quantity_is_a_new_order(self):
        n0 = self.count()
        self.assertEqual(self.make(5).status_code, 200)
        self.assertEqual(self.make(6).status_code, 200)
        self.assertEqual(self.count(), n0 + 2)


if __name__ == "__main__":
    unittest.main()
