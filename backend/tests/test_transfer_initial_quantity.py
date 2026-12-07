"""A lot that arrives at a branch in more than one shipment keeps quantity and initial_quantity in step (#1790).

`initial_quantity` is what the batch ever held. The purchase path raises it on every receipt; a transfer that only
raised `quantity` left the destination lot reading as if units had left it, so its expiry could never be corrected -
and the replacement the refusal asks for is refused too, because the lot number is already at that branch.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_trinit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'trinit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransferInitialQuantity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.src, cls.dst = branches[0].id, branches[1].id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _medicine(self, barcode, boxes):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=20, min_stock=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.src, batch_number="QC-T7-A",
                                 expiry_date=clock.today() + timedelta(days=300), quantity=boxes,
                                 initial_quantity=boxes, purchase_price=10, selling_price=20, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def _dest(self, medicine_id):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch)
                 .filter(MedicineBatch.medicine_id == medicine_id, MedicineBatch.branch_id == self.dst)
                 .order_by(MedicineBatch.id).first())
            return b.id, b.quantity, b.initial_quantity
        finally:
            db.close()

    def _ship_and_receive(self, medicine_id, qty):
        r = self.c.post("/api/transfers/ship", headers=self.h,
                        json={"from_branch_id": self.src, "to_branch_id": self.dst,
                              "medicine_id": medicine_id, "quantity": qty})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/transfers/{r.json()['id']}/receive", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_lot_that_arrives_in_two_shipments_stays_editable(self):
        mid = self._medicine("QC-INIT-1", 2)
        self._ship_and_receive(mid, 1)
        self._ship_and_receive(mid, 1)
        batch_id, quantity, initial = self._dest(mid)
        self.assertEqual((quantity, initial), (2, 2))
        r = self.c.patch(f"/api/medicines/batches/{batch_id}", headers=self.h,
                         json={"expiry_date": (clock.today() + timedelta(days=280)).isoformat()})
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_one_step_branch_transfer_also_raises_initial_quantity(self):
        mid = self._medicine("QC-INIT-2", 6)
        for _ in range(2):
            r = self.c.post("/api/branches/transfers", headers=self.h,
                            json={"from_branch_id": self.src, "to_branch_id": self.dst,
                                  "medicine_id": mid, "quantity": 3})
            self.assertEqual(r.status_code, 200, r.text)
        batch_id, quantity, initial = self._dest(mid)
        self.assertEqual((quantity, initial), (6, 6))
        r = self.c.patch(f"/api/medicines/batches/{batch_id}", headers=self.h,
                         json={"expiry_date": (clock.today() + timedelta(days=280)).isoformat()})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
