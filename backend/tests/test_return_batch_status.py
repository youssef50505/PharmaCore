"""Invoice-less returns cannot put stock back into a batch that was disposed or sent back to the supplier."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retbatch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retbatch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnBatchStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False).first()  # noqa: E712
            cls.med_id = med.id
            far = date.today() + timedelta(days=300)
            cls.batches = {}
            for status in ("disposed", "returned", "active"):
                b = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"RB-{status}", quantity=0,
                                  expiry_date=far, purchase_price=1.0, status=status)
                db.add(b)
                db.flush()
                cls.batches[status] = b.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        sale = cls.c.post("/api/sales", headers=cls.h, json={"branch_id": 1, "items": [{"medicine_id": cls.med_id, "quantity": 2}],
                                                              "payment_method": "cash", "amount_paid": 100000})
        assert sale.status_code == 200, sale.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def give_back(self, batch_id):
        return self.c.post("/api/returns", headers=self.h, json={"items": [{"medicine_id": self.med_id, "quantity": 1, "batch_id": batch_id}]})

    def batch(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return b.status, b.quantity
        finally:
            db.close()

    def test_closed_batches_stay_closed(self):
        for status in ("disposed", "returned"):
            r = self.give_back(self.batches[status])
            self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_unavailable"), r.text)
            self.assertEqual(self.batch(self.batches[status]), (status, 0))

    def test_active_batch_still_takes_the_stock(self):
        r = self.give_back(self.batches["active"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.batch(self.batches["active"]), ("active", 1))


if __name__ == "__main__":
    unittest.main()
