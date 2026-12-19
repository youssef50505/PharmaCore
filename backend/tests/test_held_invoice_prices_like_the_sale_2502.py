"""A parked cart quotes what the sale will charge (#2502).

The issue measured the two sides disagreeing: with the shop on the batch price, `POST /api/held-invoices` quoted the
catalogue's 68.00, `POST /api/held-invoices/{id}/resume` handed the same cart back, and `POST /api/sales` with that
very payload answered 409 `price_changed` - "the price moved from 68.00 to 50.00". The screen's own "resume" button
returned a cart the server refused, and the slip printed for the customer said 68 while the till charged 50.

On main today both sides read `get_settings_dict()["pricing_policy"]`, and since #2347 that reader maps the retired
`batch_price` value to `default_price`, so the two price from the same place. This file pins that: it stores the old
`batch_price` value the way a migrated database still carries it, prices a parked cart, resumes it, and completes the
sale from exactly what the resume returned.

It is written as a guard rather than a fix because the disagreement no longer reproduces; a guard is what keeps a
future pricing policy from splitting the two sides again.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_heldprice_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'heldprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

CATALOGUE_PRICE = 68.0
BATCH_PRICE = 50.0


class HeldInvoiceQuotesTheSaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="HELD PRICE MED", name_ar="دواء السعر المعلق", barcode="HELD-1",
                           purchase_price=40.0, selling_price=CATALOGUE_PRICE, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="HP-1", quantity=50,
                                 purchase_price=40.0, selling_price=BATCH_PRICE,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            # the retired value, stored the way a migrated shop still carries it
            row = db.query(SystemSetting).filter(SystemSetting.key == "pricing_policy").first()
            if row is None:
                db.add(SystemSetting(key="pricing_policy", value="batch_price"))
            else:
                row.value = "batch_price"
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = cls._login("admin")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def _login(cls, role):
        password = {"admin": "admin123", "pharmacist": "pharma123"}[role]
        r = cls.c.post("/api/auth/login", json={"username": role, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_a_parked_cart_completes_from_what_the_resume_returned(self):
        """The issue's exact sequence: park, resume, sell the resumed cart. No 409, one price."""
        parked = self.c.post("/api/held-invoices", headers=self.h, json={
            "branch_id": 1,
            "payment_method": "cash",
            "amount_paid": CATALOGUE_PRICE,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box", "discount_amount": 0}],
        })
        self.assertEqual(parked.status_code, 200, parked.text)
        held = parked.json()
        parked_cart = held.get("cart") or held.get("sale_payload") or held
        parked_lines = parked_cart.get("lines") or parked_cart.get("items") or []
        self.assertTrue(parked_lines, f"the parked cart came back with no lines: {held}")
        first = parked_lines[0]
        self.assertEqual(float(first.get("unit_price", first.get("selling_price", 0))), CATALOGUE_PRICE,
                         f"the parked cart quoted something other than the catalogue price: {first}")

        resumed = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.h)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        body = resumed.json()
        cart = body.get("cart") or body.get("sale_payload") or body

        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1,
            "payment_method": "cash",
            "amount_paid": CATALOGUE_PRICE,
            "items": [{"medicine_id": line["medicine_id"], "quantity": line["quantity"],
                       "unit": line["unit"], "unit_price": line.get("unit_price"),
                       "discount_amount": 0} for line in (cart.get("lines") or cart.get("items") or [])],
        })
        self.assertNotEqual(sale.status_code, 409,
                            f"the resumed cart was refused as a price change: {sale.text}")
        self.assertEqual(sale.status_code, 200, sale.text)
        sold = sale.json()
        lines = sold.get("lines") or sold.get("items") or []
        self.assertTrue(lines, f"the sale came back with no lines: {sold}")
        line = lines[0]
        self.assertEqual(float(line.get("unit_price", line.get("selling_price", 0))), CATALOGUE_PRICE,
                         "the till charged a price the parked cart never showed the customer")


if __name__ == "__main__":
    unittest.main()
