"""POS tax rate comes from the shop setting, not from the till (TC-POS-SEC-20..23)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_postax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'postax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PosTaxRateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="till", full_name_en="t", full_name_ar="t", password_hash=sec.hash_password("pw12345678"),
                        role="assistant", branch_id=1, salary=1.0, is_active=True))
            med = Medicine(name_en="Tax Med", name_ar="دواء", barcode="TAX-1", purchase_price=5.0, selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="T", quantity=500, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for u, p in (("admin", "admin123"), ("till", "pw12345678")):
            cls.h[u] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def set_rate(self, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def sale(self, who, **over):
        body = {"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=self.h[who], json=body)

    def test_20_a_till_that_states_a_rate_the_shop_does_not_charge_is_refused(self):
        # Repointed 0 -> 5: a stated zero is no longer a refused rate on a rated shop (a shipped desktop sends it as a
        # placeholder, and it is now read as "left out" - see test_legacy_zero_tax_rate.py). A number the shop really
        # does not charge is still refused, which is the rule this test is about.
        self.set_rate(14)
        r = self.sale("till", tax_rate=5)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "tax_rate_missing")
        self.assertIn("14%", r.json()["detail"])
        self.assertIn("5%", r.json()["detail"])

    def test_21_a_till_cannot_pick_another_rate(self):
        self.set_rate(14)
        self.assertEqual(self.sale("till", tax_rate=1).status_code, 422)
        self.assertEqual(self.sale("till", tax_rate=100).status_code, 422)
        self.assertEqual(self.sale("till", tax_rate=14).status_code, 200)

    def test_22_no_tax_shop_stays_untaxed(self):
        self.set_rate(0)
        r = self.sale("till", tax_rate=0)
        self.assertAlmostEqual(r.json()["total_amount"], 100.0, places=2)
        self.assertEqual(self.sale("till", tax_rate=14).status_code, 403)

    def test_23_the_owner_may_give_a_shop_with_no_rate_one(self):
        # A shop with no rate has to be given one by someone, and that is the owner's call: the till still cannot
        # (test_22). On a shop that has a rate, nobody may charge another one - that is the 422 in
        # test_sale_tax_rate_contract.py, branch 3.
        self.set_rate(0)
        r = self.sale("admin", tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["total_amount"], 114.0, places=2)


if __name__ == "__main__":
    unittest.main()
