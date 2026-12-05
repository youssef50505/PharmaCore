"""One invoice may list the same medicine once per unit (a box and some strips together, a supported
payload: the API only refuses a repeated (medicine, unit) pair). Boxes are deducted with a conditional
SQL UPDATE, strips and tablets through the ORM's absolute quantity/loose_units write. On one batch the
ORM write at flush time puts back the quantities it read before the box UPDATE ran, so the box left the
shelf and stayed in stock. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mixedunit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mixedunit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import serialize_medicine  # noqa: E402

TPB = 30          # tablets per box
STRIP_TABS = 10   # tablets per strip


class PosMixedUnitStock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="MIX-ONE", name_ar="MIX-ONE", barcode="MIX-ONE",
                           purchase_price=5, selling_price=30, min_stock=0,
                           strips_per_box=3, tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="MIX-B1", quantity=5,
                                  purchase_price=5, selling_price=30,
                                  expiry_date=clock.today() + timedelta(days=200), status="active")
            db.add(batch)
            db.commit()
            cls.med_id, cls.batch_id = med.id, batch.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _left_tablets(self):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, self.batch_id)
            db.refresh(b)
            return b.quantity * TPB + (b.loose_units or 0)
        finally:
            db.close()

    def test_a_box_and_strips_of_one_medicine_take_both_out_of_the_same_batch(self):
        before = self._left_tablets()
        self.assertEqual(before, 5 * TPB)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [
                {"medicine_id": self.med_id, "unit": "box", "quantity": 1},
                {"medicine_id": self.med_id, "unit": "strip", "quantity": 2},
            ],
        })
        self.assertEqual(r.status_code, 200, r.text)
        # one box (30 tablets) plus two strips (20) left the shelf: 100 remain, not 130
        self.assertEqual(self._left_tablets(), before - TPB - 2 * STRIP_TABS,
                         "the box and the strips must both come off the same batch")

        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            self.assertEqual(serialize_medicine(med, 1)["available_tablets"], before - TPB - 2 * STRIP_TABS,
                             "the catalogue must show what the batch really holds")
        finally:
            db.close()

    def test_the_shelf_loses_the_same_whichever_order_the_lines_came_in(self):
        start = self._left_tablets()
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [
                {"medicine_id": self.med_id, "unit": "strip", "quantity": 2},
                {"medicine_id": self.med_id, "unit": "box", "quantity": 1},
            ],
        })
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        # box at 30.00 plus two strips at 10.00 each
        self.assertAlmostEqual(body["total_amount"], 50.0, places=2)
        self.assertEqual(self._left_tablets(), start - TPB - 2 * STRIP_TABS,
                         "line order on the invoice must not change what leaves the shelf")


if __name__ == "__main__":
    unittest.main()
