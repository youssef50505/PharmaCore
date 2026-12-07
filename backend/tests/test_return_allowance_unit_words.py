"""The refusal that says how much is still returnable has to talk in the unit the medicine is sold in: a medicine
sold by the box only must never be counted in tablets, and a tablet-sold one must not be counted in boxes.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retunit_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ru.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnAllowanceUnitWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            box_only = Medicine(name_en="BOXONLY", name_ar="علبة بس", barcode="PHC-UNIT-01",
                                purchase_price=40, selling_price=100, min_stock=0,
                                strips_per_box=1, tablets_per_strip=1)
            tablets = Medicine(name_en="TABLETED", name_ar="بالقرص", barcode="PHC-UNIT-02",
                               purchase_price=10, selling_price=50, min_stock=0,
                               strips_per_box=3, tablets_per_strip=10)
            db.add_all([box_only, tablets])
            db.flush()
            for m in (box_only, tablets):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"U-{m.id}",
                                     expiry_date=clock.today() + timedelta(days=200), quantity=10, loose_units=0,
                                     initial_quantity=10, purchase_price=10, status="active"))
            db.commit()
            cls.box_id, cls.tab_id = box_only.id, tablets.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text
        for mid in (cls.box_id, cls.tab_id):  # two boxes of each sold, so two boxes' worth is returnable
            r = cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
                "items": [{"medicine_id": mid, "quantity": 2}]})
            assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            cls.batches = {b.medicine_id: b.id for b in db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id.in_((cls.box_id, cls.tab_id))).all()}
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _return(self, mid, quantity):
        return self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": mid, "quantity": quantity, "batch_id": self.batches[mid]}],
            "refund_method": "cash", "reason": "customer came back without the invoice",
        })

    def test_a_medicine_sold_by_the_box_is_counted_in_boxes(self):
        r = self._return(self.box_id, 5)  # two boxes sold, five asked for
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "return_quantity_exceeds_sales")
        detail = body["detail"]
        self.assertIn("5 boxes", detail, "a box-only medicine is counted in boxes")
        self.assertIn("2 boxes", detail, "and the refusal says how many boxes are still returnable")
        # the count agrees with its noun now (#1716): five takes علب, and the two still returnable take the dual
        self.assertIn("5 علب", detail, "the Arabic sentence counts boxes too")
        self.assertIn("علبتان", detail, "and the two still returnable carry the dual")
        self.assertNotIn("tablet", detail, "a box-only item must never talk about tablets")
        self.assertNotIn("قرص", detail)

    def test_a_medicine_sold_by_the_tablet_is_counted_in_tablets(self):
        r = self._return(self.tab_id, 3)  # two boxes sold = 60 tablets, three asked for = 90
        self.assertEqual(r.status_code, 409, r.text)
        detail = r.json()["detail"]
        self.assertIn("90 tablets", detail)
        self.assertIn("60 tablets", detail)
        self.assertIn("قرص", detail)


if __name__ == "__main__":
    unittest.main()
