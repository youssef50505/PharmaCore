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

from app.core import clock  # noqa: E402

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
            far = clock.today() + timedelta(days=300)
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


class ReturnNeedsOpenShiftTests(unittest.TestCase):
    def test_refund_and_returns_need_an_open_shift(self):
        # reuses the module's database: close the open shift, then every money-back route says shift_required
        ReturnBatchStatusTests.setUpClass()
        try:
            c, h = ReturnBatchStatusTests.c, ReturnBatchStatusTests.h
            med = ReturnBatchStatusTests.med_id
            sale = c.post("/api/sales", headers=h, json={"branch_id": 1, "items": [{"medicine_id": med, "quantity": 2}],
                                                         "payment_method": "cash", "amount_paid": 100000}).json()
            shift = c.get("/api/shifts/current?branch_id=1", headers=h).json()["shift"]
            closed = c.post(f"/api/shifts/{shift['id']}/close", headers=h, json={"counted_cash": 0, "difference_reason": "test close"})
            self.assertEqual(closed.status_code, 200, closed.text)
            item_id = sale["items"][0]["id"]
            for r in (
                c.post(f"/api/sales/{sale['id']}/refund", headers=h),
                c.post(f"/api/sales/{sale['id']}/returns", headers=h, json={"items": [{"sale_item_id": item_id, "quantity": 1}]}),
                c.post("/api/returns", headers=h, json={"items": [{"medicine_id": med, "quantity": 1}]}),
            ):
                self.assertEqual((r.status_code, r.json().get("code")), (409, "shift_required"), r.text)
        finally:
            engine.dispose()
