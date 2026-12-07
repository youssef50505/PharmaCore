"""Zero input VAT has three causes, and the return names the one it is (#2281).

The sheet used to print "taken back in full by supplier credit notes" for any zero on a month where tax had been
entered, so a month whose purchase order was recorded with `tax_amount 0` and which held no credit note at all was
given a reason that never happened - on a document that goes to the tax authority (#2181, #2272).

- no purchase recorded in the month -> `input_vat` is null, `input_vat_zero_reason` is `not_recorded`
- orders recorded with no tax on them -> `input_vat` is 0.00, reason `no_tax_entered`, no notes behind it
- supplier credit notes took the tax back -> reason `wiped_by_credit_notes`, and the notes are counted
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatinput_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'input.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Sale, SaleItem,  # noqa: E402
                        Shift, ShiftMember, Supplier, SupplierCreditNote)
from app.models import SystemSetting  # noqa: E402
from app.core import clock  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _set_shop_tax_rate(rate):
    """The shop's rate is the shop's setting, not the line's: a sale may not state a rate the shop does not have."""
    db = SessionLocal()
    try:
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if row is None:
            db.add(SystemSetting(key="tax_rate", value=str(rate)))
        else:
            row.value = str(rate)
        db.commit()
    finally:
        db.close()


class VatInputVatZero(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the seeded orders and notes are dated around today: these cases read months in 2023, which they cannot
            # reach, so nothing is deleted and no foreign key is broken to make a month look empty
            cls.supplier_id = db.query(Supplier.id).first()[0]
            med = Medicine(name_en="IV-ZERO", name_ar="مدخلات", barcode="IV-ZERO", purchase_price=100,
                           selling_price=100, min_stock=0, tax_treatment="shop", egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="IV-B", quantity=50,
                                 loose_units=0, initial_quantity=50, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cls.med_id = med.id
            db.commit()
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

    def _order(self, number, day, tax, quantity=5, unit_cost=100):
        db = SessionLocal()
        try:
            po = PurchaseOrder(po_number=number, supplier_id=self.supplier_id, branch_id=1, status="received",
                               total_amount=quantity * unit_cost, tax_amount=tax, order_date=day, received_date=day)
            db.add(po)
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=self.med_id, quantity_ordered=quantity,
                                     quantity_received=quantity, unit_cost=unit_cost))
            db.commit()
            return po.id
        finally:
            db.close()

    def _note(self, number, po_id, day, tax):
        db = SessionLocal()
        try:
            db.add(SupplierCreditNote(credit_number=number, supplier_id=self.supplier_id, purchase_order_id=po_id,
                                      medicine_id=self.med_id, quantity=5, amount=500, tax_amount=tax,
                                      created_at=datetime(day.year, day.month, day.day, 12, 0, 0)))
            db.commit()
        finally:
            db.close()

    def _sell(self, month):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                "items": [{"medicine_id": self.med_id, "quantity": 2}], "tax_rate": 14}
        r = _set_shop_tax_rate(body.get("tax_rate", 0))
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)
        sale_id = r.json()["id"]
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale_id).one()
            row.created_at = datetime(month[0], month[1], 15, 12, 0, 0)
            db.commit()
        finally:
            db.close()

    def _report(self, month):
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_a_month_with_no_purchase_recorded_sends_no_input_vat_and_says_so(self):
        body = self._report("2023-02")
        self.assertIsNone(body["input_vat"], body)
        self.assertEqual("not_recorded", body["input_vat_zero_reason"], body)
        self.assertEqual(0, body["supplier_credit_notes"], body)

    def test_orders_recorded_without_tax_are_zero_and_are_not_blamed_on_credit_notes(self):
        self._order("IV-PO-1", date(2023, 3, 10), tax=0)
        body = self._report("2023-03")
        self.assertEqual(0.0, body["input_vat"], body)
        self.assertEqual("no_tax_entered", body["input_vat_zero_reason"], body)
        self.assertEqual(0, body["supplier_credit_notes"], body)
        # the order was recorded, so the month is recorded: its zero is a real zero, not an unentered figure (#2181)
        self.assertTrue(body["input_vat_recorded"], body)

    def test_credit_notes_that_take_the_whole_tax_back_are_named_and_counted(self):
        po_id = self._order("IV-PO-2", date(2023, 4, 10), tax=100)
        self._note("IV-CN-1", po_id, date(2023, 4, 20), tax=100)
        body = self._report("2023-04")
        self.assertEqual(0.0, body["input_vat"], body)
        self.assertEqual("wiped_by_credit_notes", body["input_vat_zero_reason"], body)
        self.assertEqual(1, body["supplier_credit_notes"], body)
        self.assertTrue(body["input_vat_recorded"], body)

    def test_a_month_with_a_sale_and_no_purchase_states_no_net_payable(self):
        # 200.00 sold at 14% and no purchase recorded: the output tax is 28.00, but the payable nets it against input
        # VAT nobody entered, so the paper may not print a final figure for it (#2281)
        self._sell((2023, 6))
        body = self._report("2023-06")
        self.assertIsNone(body["input_vat"], body)
        self.assertEqual("not_recorded", body["input_vat_zero_reason"], body)
        self.assertIsNone(body["net_vat_payable"], body)
        self.assertEqual(28.0, body["net_tax_due"], body)

    def test_a_month_that_paid_input_vat_carries_no_reason(self):
        self._order("IV-PO-3", date(2023, 5, 10), tax=100)
        body = self._report("2023-05")
        self.assertEqual(100.0, body["input_vat"], body)
        self.assertIsNone(body["input_vat_zero_reason"], body)
        self.assertEqual(0, body["supplier_credit_notes"], body)


if __name__ == "__main__":
    unittest.main()
