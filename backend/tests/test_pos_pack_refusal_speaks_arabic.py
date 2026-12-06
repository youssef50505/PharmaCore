"""A pack that cannot be sold in the unit the till asked for is refused in Arabic, naming the medicine.

The demo catalogue is one strip of one tablet per box, so the strip column is dead for every demo medicine and the
refusal behind it is what the pharmacist actually meets. It answered in English only, which the counter cannot act
on: the cashier reads Arabic, the till shows the server's detail verbatim. The code stays `quantity_invalid` so the
till can still branch on it, and the server's English sentence stays in the answer after the Arabic one.
main agent decision 16:28 (owner P0: the POS does not sell by strip or tablet).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packrefusal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packrefusal.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PackRefusalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def med(self, barcode, strips_per_box, tablets_per_strip, price=30, boxes=5):
        with SessionLocal() as db:
            m = Medicine(name_en="Panadol Extra", name_ar="بانادول إكسترا", barcode=barcode,
                         strips_per_box=strips_per_box, tablets_per_strip=tablets_per_strip,
                         purchase_price=20, selling_price=price)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"B-{barcode}", quantity=boxes,
                                 loose_units=0, purchase_price=20, selling_price=price,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            return m.id

    def line_price(self, medicine_id, unit, quantity=1):
        return self.c.get("/api/sales/line-price", headers=self.h,
                          params={"medicine_id": medicine_id, "branch_id": 1, "quantity": quantity, "unit": unit})

    def sell(self, medicine_id, unit, quantity=1):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": medicine_id, "quantity": quantity, "unit": unit}]})

    def assert_arabic_refusal(self, r, unit_ar):
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body["code"], "quantity_invalid")  # the till branches on the code: unchanged
        detail = body["detail"]
        self.assertIn("بانادول إكسترا", detail)      # the medicine, in the script the pharmacist reads
        self.assertIn("بالعلبة بس", detail)          # sold by the box only
        self.assertIn(unit_ar, detail)               # and which unit it is not sold in
        self.assertIn("Panadol Extra", detail)       # the English answer is still there for an English client
        self.assertIn("not sold by", detail)

    def test_a_strip_refusal_on_the_line_price_speaks_arabic(self):
        # one strip of one tablet in a box: this pack cannot be sold by the strip
        m = self.med("REF-STRIP-1", strips_per_box=1, tablets_per_strip=1)
        self.assert_arabic_refusal(self.line_price(m, "strip"), "بالشريط")

    def test_a_tablet_refusal_on_the_sale_speaks_arabic(self):
        m = self.med("REF-TAB-1", strips_per_box=1, tablets_per_strip=1)
        self.assert_arabic_refusal(self.sell(m, "tablet"), "بالحبة")

    def test_a_medicine_that_really_has_strips_is_still_priced_and_sold_by_the_strip(self):
        # the refusal above must not swallow the normal strip sale: 3 strips of 10 in a box, 30.00 a box
        m = self.med("REAL-STRIP-1", strips_per_box=3, tablets_per_strip=10)
        r = self.line_price(m, "strip", quantity=2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["unit_price"], 10.0)
        self.assertEqual(r.json()["line_total"], 20.0)
        sold = self.sell(m, "strip", quantity=2)
        self.assertEqual(sold.status_code, 200, sold.text)
        with SessionLocal() as db:
            batch = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "B-REAL-STRIP-1").one()
            self.assertEqual(batch.quantity, 4)        # 5 boxes less the 20 tablets of two strips
            self.assertEqual(batch.loose_units, 10)    # one box opened, one strip left loose


if __name__ == "__main__":
    unittest.main()
