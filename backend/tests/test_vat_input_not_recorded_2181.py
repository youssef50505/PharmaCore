"""An input-VAT figure nobody entered is null, not zero (#2181).

`/api/reports/vat` said `input_vat_recorded: false` and `input_vat: 0.00` in the same breath: the flag said the
month's purchases were never entered, and the number said they carried no VAT to deduct. A pharmacy hands this
return to the tax authority, so the two readings are not the same answer.

The flag is read from the orders themselves, not from a total above zero, so a month of orders whose tax really is
zero still reports a recorded zero - the difference this file pins:

  * no order in the month: `input_vat_recorded` false, `input_vat` and `net_vat_payable` null;
  * an order received with no tax: `input_vat_recorded` true, `input_vat` 0.00, `net_vat_payable` a number.

`net_tax_due` is the output-only figure it always was and stays a number in both cases.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vat_input_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vi.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, Shift, ShiftMember, Supplier, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class VatInputNotRecorded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # the demo orders are not this file's subject and cannot be deleted (items point at them): they are
            # parked as pending, which is a state no receipt reads
            db.query(PurchaseOrder).update({"status": "pending"})
            # Declared, not defaulted: the catalogue default is exempt, and this drill needs a taxable sale.
            med = Medicine(name_en="VAT-INPUT", name_ar="صنف", barcode="VI-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="VI-B1", quantity=500,
                                 loose_units=0, initial_quantity=500, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med_id = med.id
            cls.supplier_id = db.query(Supplier).first().id if db.query(Supplier).first() else None
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        # one taxable sale this month, so the return has output VAT to net against
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert r.status_code == 200, r.text
        cls.month = clock.today().strftime("%Y-%m")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def vat(self):
        r = self.c.get(f"/api/reports/vat?month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _clear_orders(self):
        db = SessionLocal()
        try:
            db.query(PurchaseOrder).update({"status": "pending"})
            db.commit()
        finally:
            db.close()

    def test_no_purchases_entered_reports_null_not_zero(self):
        self._clear_orders()
        body = self.vat()
        self.assertFalse(body["input_vat_recorded"], "no order was entered this month")
        self.assertIsNone(body["input_vat"], "a figure nobody entered is not zero: it is null")
        self.assertIsNone(body["net_vat_payable"], "a payable netted against missing data is not a number")
        self.assertGreater(body["net_tax_due"], 0.0, "the output-only figure is untouched by any of this")

    def test_an_order_whose_tax_is_zero_is_recorded_and_its_zero_is_real(self):
        db = SessionLocal()
        try:
            self.assertIsNotNone(self.supplier_id, "the seed has a supplier to receive an order from")
            db.add(PurchaseOrder(po_number="VI-PO-1", supplier_id=self.supplier_id, branch_id=1,
                                 status="received", total_amount=100.0, tax_amount=0,
                                 order_date=clock.today(), received_date=clock.today()))
            db.commit()
        finally:
            db.close()
        body = self.vat()
        self.assertTrue(body["input_vat_recorded"], "an order was received this month, so the month is recorded")
        self.assertEqual(body["input_vat"], 0.0, "a recorded zero is a zero, not a missing figure")
        self.assertIsNotNone(body["net_vat_payable"])
        self.assertAlmostEqual(float(body["net_vat_payable"]), float(body["net_tax_due"]), places=2,
                               msg="no tax to deduct, so the payable is the output tax - a real number")


if __name__ == "__main__":
    unittest.main()
