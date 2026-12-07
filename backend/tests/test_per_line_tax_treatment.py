"""A mixed basket is taxed line by line (#1683).

A pharmacy sells VAT-exempt medicine beside taxable supplements. Today one shop rate is applied to the whole
discounted subtotal, so an exempt line is charged the shop's VAT - and the e-invoice declares it at that rate.
This is the failing test from the ticket, written against the numbers its own steps produce: two 100.00 items, one
carrying an exempt EGS code, at a 14% shop rate, must charge 14.00 of VAT and not 28.00. Isolated temporary SQLite.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_linetax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import clock  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PerLineTaxTreatment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="PHC-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="PHC-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "TAX-B1"), (exempt, "TAX-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50, loose_units=0,
                                     initial_quantity=50, purchase_price=40, expiry_date=clock.today() + timedelta(days=300),
                                     status="active"))
            db.commit()
            cls.plain_id, cls.exempt_id = plain.id, exempt.id
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, lines):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "items": lines,
        })

    def test_an_exempt_line_is_not_taxed_with_the_taxable_one(self):
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 1},
                        {"medicine_id": self.exempt_id, "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        # 100.00 taxable at 14% = 14.00; 100.00 exempt = 0.00
        self.assertEqual(float(sale["tax_amount"]), 14.0,
                         "the exempt medicine was charged the shop's VAT with the taxable item")
        self.assertEqual(float(sale["total_amount"]), 214.0)

    def test_a_basket_of_shop_rate_lines_is_unchanged(self):
        """Nothing moves for a shop that has not classified anything: this is today's arithmetic, pinned."""
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 4}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        sale = sale.get("sale", sale)
        self.assertEqual(float(sale["subtotal"]), 400.0)
        self.assertEqual(float(sale["tax_amount"]), 56.0, "400.00 at 14%")
        self.assertEqual(float(sale["total_amount"]), 456.0)


if __name__ == "__main__":
    unittest.main()
