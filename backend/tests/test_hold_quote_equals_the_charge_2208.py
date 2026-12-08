"""A parked cart is quoted the total the sale collects, exempt lines included (#2208).

The held slip is the figure the counter hands the customer, so it has to be the figure the invoice charges for the
same cart. The estimate priced the whole cart at the shop rate, so a cart of exempt medicines was quoted a tax the
invoice never collects.

The shop rate here is 14 on purpose: the hold-limits file pins the rate to zero for its own round numbers, and this
defect hides behind that pin. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_holdquote_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'holdquote.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class HoldQuoteEqualsTheChargeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            shop = Medicine(name_en="QTC-SHOP", name_ar="خاضع", barcode="QTC1", purchase_price=50, selling_price=50,
                            min_stock=0, egs_tax_code="EG-200002-02")
            exm = Medicine(name_en="QTC-EXM", name_ar="معفى", barcode="QTC2", purchase_price=50, selling_price=50,
                           min_stock=0, egs_tax_code="EG-100001-01", tax_treatment="exempt",
                           tax_reason_code="vat_exempt_medicine")
            db.add_all([shop, exm])
            db.flush()
            for med in (shop, exm):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"QB{med.id}", quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=50,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.shop_id, cls.exm_id = shop.id, exm.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})
        opened = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _cart(self, items, discount):
        return {"branch_id": 1, "payment_method": "cash", "amount_paid": 1000.0, "discount_amount": discount,
                "items": items}

    def _quoted_and_charged(self, items, discount=10.0):
        """The same cart parked and then rung: the estimate the customer is told, and the sale that collects it."""
        parked = self.c.post("/api/held-invoices", headers=self.h["cashier"], json=self._cart(items, discount))
        self.assertEqual(200, parked.status_code, parked.text)
        quoted = Decimal(str(parked.json()["estimated_total"]))
        sold = self.c.post("/api/sales", headers=self.h["cashier"], json=self._cart(items, discount))
        self.assertEqual(200, sold.status_code, sold.text)
        return quoted, sold.json()

    def test_an_exempt_cart_is_quoted_what_it_is_charged(self):
        quoted, sold = self._quoted_and_charged([{"medicine_id": self.exm_id, "quantity": 2}])
        charged = Decimal(str(sold["total_amount"]))
        self.assertEqual(0.0, sold["tax_amount"], "a cart of exempt medicines collects no tax")
        self.assertEqual(quoted, charged, f"the parked cart quotes {quoted} and the invoice collects {charged}")

    def test_a_mixed_cart_is_quoted_what_it_is_charged(self):
        quoted, sold = self._quoted_and_charged([{"medicine_id": self.shop_id, "quantity": 1},
                                                 {"medicine_id": self.exm_id, "quantity": 2}])
        charged = Decimal(str(sold["total_amount"]))
        self.assertEqual(quoted, charged, f"the parked cart quotes {quoted} and the invoice collects {charged}")
        db = SessionLocal()
        try:
            rows = {r.medicine_id: r for r in db.query(SaleItem).filter(SaleItem.sale_id == sold["id"]).all()}
        finally:
            db.close()
        self.assertEqual("exempt", rows[self.exm_id].tax_treatment)
        self.assertEqual(0.0, float(rows[self.exm_id].tax_amount), "the exempt line contributes no tax")
        self.assertGreater(float(rows[self.shop_id].tax_amount), 0.0, "the shop line carries the rate")


if __name__ == "__main__":
    unittest.main()
