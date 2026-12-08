"""A unit the medicine is not sold in is a refusal, not a crash (#2368).

A cash return of one tablet for a medicine with no pack numbers (`strips_per_box` and `tablets_per_strip` both NULL)
came back as `500 internal_error`: `unit_size` raised a bare ValueError on the money path, after the return row had
already been flushed. A 500 on a return means nobody knows what the server did - no 4xx ever does.

The working half is here too, and it is the reason the guard has to be narrow: a medicine with a real pack (2 strips
of 10) returns one tablet for 5.70 with 0.70 of VAT inside it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_unit2368_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'u.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturn, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class UnitNotSold2368(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            flat = Medicine(name_en="NO-PACK", name_ar="صنف بلا باكدج", barcode="NOPACK-01", purchase_price=50,
                            selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                            strips_per_box=None, tablets_per_strip=None)
            packed = Medicine(name_en="TWO-TEN", name_ar="صنف ٢×١٠", barcode="TWOTEN-01", purchase_price=50,
                              selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                              strips_per_box=2, tablets_per_strip=10)
            db.add_all([flat, packed])
            db.flush()
            for med, number in ((flat, "NOPACK-B1"), (packed, "TWOTEN-B1")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=number, quantity=100,
                                     loose_units=0, initial_quantity=100, purchase_price=50,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.flat_id, cls.packed_id = flat.id, packed.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 1000})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell_one_box(self, medicine_id: int) -> float:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": medicine_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return float(body.get("sale", body)["total_amount"])

    def return_tablet(self, medicine_id: int):
        return self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": medicine_id, "quantity": 1, "unit": "tablet"}],
            "refund_method": "cash", "reason": "returned without the invoice"})

    def test_a_medicine_with_no_pack_refuses_a_tablet_return_instead_of_crashing(self):
        self.assertAlmostEqual(self.sell_one_box(self.flat_id), 114.00, places=2)
        db = SessionLocal()
        try:
            before = db.query(SaleReturn).count()
            before_qty = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.flat_id).first().quantity
        finally:
            db.close()
        r = self.return_tablet(self.flat_id)
        self.assertEqual(400, r.status_code, f"expected a named refusal, got {r.status_code}: {r.text[:300]}")
        self.assertEqual("unit_not_sold", r.json().get("code"), r.text[:300])
        db = SessionLocal()
        try:
            self.assertEqual(before, db.query(SaleReturn).count(), "a refused return left a return row behind")
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.flat_id).first()
            self.assertEqual(before_qty, batch.quantity, "a refused return moved stock")
        finally:
            db.close()

    def test_a_medicine_with_a_pack_still_returns_one_tablet(self):
        self.assertAlmostEqual(self.sell_one_box(self.packed_id), 114.00, places=2)
        r = self.return_tablet(self.packed_id)
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertAlmostEqual(5.70, float(r.json()["refund_amount"]), places=2)
        self.assertAlmostEqual(0.70, float(r.json()["tax_amount"]), places=2)


if __name__ == "__main__":
    unittest.main()
