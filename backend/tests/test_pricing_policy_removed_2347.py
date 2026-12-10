"""#2347 - the batch-price policy is retired, not half-built.

`pricing_policy=batch_price` was a setting the owner could choose and trust while three of the four readers ignored
it: the till charged a lot's own price, the return, the held cart and the price guard kept the medicine's. This file
pins the two things that have to hold once the choice is gone:

* the settings screen cannot save it any more (the API refuses the value instead of accepting one nothing honours);
* a database that still carries it is read as the medicine's own price, so the till cannot keep charging a lot price
  behind a screen that no longer offers the choice.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_nobatchprice_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'nobatch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402


class PricingPolicyRemoved(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="POLICY-MED", name_ar="دواء السياسة", barcode="POLICY-MED", purchase_price=80,
                           selling_price=100, min_stock=0, tax_treatment="shop", egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            # a lot that carries its own price: under the retired policy the till charged 140 for this, not 100
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="POLICY-B", quantity=10,
                                 loose_units=0, initial_quantity=10, purchase_price=80, selling_price=140,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _stored_policy(self, value):
        """Write the retired value straight into the table: no API accepts it any more, which is the point."""
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "pricing_policy").first()
            if row is None:
                db.add(SystemSetting(key="pricing_policy", value=value))
            else:
                row.value = value
            db.commit()
        finally:
            db.close()

    def test_the_retired_policy_cannot_be_saved_from_the_settings_screen(self):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"pricing_policy": "batch_price"}})
        self.assertEqual(422, r.status_code, r.text)
        self.assertIn("pricing_policy", r.text)
        db = SessionLocal()
        try:
            self.assertNotEqual("batch_price", get_settings_dict(db).get("pricing_policy"))
        finally:
            db.close()

    def test_the_remaining_policy_still_saves(self):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"pricing_policy": "default_price"}})
        self.assertEqual(200, r.status_code, r.text)

    def test_a_database_that_still_carries_it_reads_as_the_medicine_price(self):
        self._stored_policy("batch_price")
        db = SessionLocal()
        try:
            self.assertEqual("default_price", get_settings_dict(db).get("pricing_policy"),
                             "the retired policy must not survive a read: the till would keep charging lot prices")
        finally:
            db.close()
        self.assertEqual("default_price", self.c.get("/api/settings", headers=self.h).json().get("pricing_policy"))

    def test_the_till_charges_the_medicine_price_not_the_lot_price(self):
        self._stored_policy("batch_price")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000.0,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertEqual(100.0, body["total_amount"],
                         f"the shelf price is 100 and the lot's own price is 140: {body}")
        self.assertEqual(100.0, body["items"][0]["unit_price"], body)


if __name__ == "__main__":
    unittest.main()
