"""A no-invoice return is bounded by what this branch actually sold and has not taken back yet. When the cashier
asks for more, the refusal has to say how much is left and say it in the language the till is in, or the only way
forward is guessing a smaller number. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retallow_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ra.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnAllowanceMessage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="ALLOW-TEST", name_ar="اختبار المتاح", barcode="PHC-ALLOW-01",
                           purchase_price=10, selling_price=50, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="ALLOW-B1",
                                 expiry_date=clock.today() + timedelta(days=200), quantity=10, loose_units=0,
                                 initial_quantity=10, purchase_price=10, status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text
        # two boxes sold, so two boxes' worth of tablets is returnable without an invoice
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": cls.med_id, "quantity": 2}],
        })
        assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            cls.batch_id = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == cls.med_id).first().id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _return(self, quantity):
        return self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "batch_id": self.batch_id}],
            "refund_method": "cash", "reason": "customer came back without the invoice",
        })

    def test_asking_for_more_than_was_sold_says_how_much_is_left(self):
        r = self._return(3)  # only two boxes were sold
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "return_quantity_exceeds_sales")
        detail = body["detail"]
        self.assertIn("60", detail, "the refusal must say how many tablets are still returnable")
        self.assertIn("90", detail, "the refusal must say what was asked for, so the cashier can see the gap")
        self.assertIn("مينفعش ترجّع", detail, "the Arabic till must carry the same sentence")

    def test_the_owner_approval_refusal_is_bilingual(self):
        # a return above the cash-out threshold needs the owner: the pharmacist has to be told so in Arabic too
        r = self._return(2)
        if r.status_code == 403:
            detail = r.json()["detail"]
            self.assertIn("لازم المالك يعملها", detail)
        else:
            self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
