"""A return in a unit the medicine is not sold in.

A box of loose tablets (one strip per box) has no strip to hand back: one "strip" of it is the whole box. The
request has to be refused, not quietly priced as a box - a cashier who picks the wrong unit must not refund the
whole pack and take a whole box back into stock. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_returnunit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'returnunit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TPB = 10  # one strip of ten tablets: the box is the only way this medicine is sold


class ReturnUnitNotSold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="UNIT-ONE", name_ar="UNIT-ONE", barcode="UNIT-ONE",
                           purchase_price=5, selling_price=30, min_stock=0,
                           strips_per_box=1, tablets_per_strip=TPB)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="UNIT-B1", quantity=10,
                                  purchase_price=5, selling_price=30,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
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

    def _stock(self):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, self.batch_id)
            db.refresh(b)
            return b.quantity, b.loose_units or 0
        finally:
            db.close()

    def test_a_strip_off_a_box_only_medicine_is_refused_not_priced_as_a_whole_box(self):
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 2}],
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id, sale_item_id = sale.json()["id"], sale.json()["items"][0]["id"]
        before = self._stock()

        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale_item_id, "quantity": 1, "unit": "strip"}], "reason": "customer"})
        self.assertEqual(r.status_code, 400, r.text)
        detail = r.json()
        self.assertEqual(detail.get("code"), "return_unit_invalid", detail)
        self.assertEqual(self._stock(), before, "a refused return must not move stock")

        # and the units the medicine is sold in still work
        ok = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale_item_id, "quantity": 1, "unit": "box"}], "reason": "customer"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(float(ok.json()["refund_amount"]), 30.00)


if __name__ == "__main__":
    unittest.main()
