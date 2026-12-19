"""Verified rule: the VAT return is built from the sales and purchase tables, and it must land on the ledger's own 2100.

The return is computed twice: `vat_report` reads the sales lines by their treatment plus the purchase orders' tax, while
`ledger._sale_entries` / `_purchase_entries` / `_supplier_credit_entries` book the same money into account 2100. Two
independent paths over one month is exactly the shape that drifts, so the tie is pinned here on a month that has all
four movements: a taxed sale, an invoice-linked sale return, a received order with input VAT, and a supplier return.

Two defects are pinned as expected failures, each named after its issue:
  #2074  the generic return (`POST /api/returns`) refunds the net only and reverses no VAT;
  #2075  an expense cannot carry input VAT at all, so VAT paid on utilities never reaches the return.

When either is fixed, the marker fails as an unexpected success and must be removed.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_vat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'v.db').as_posix()}"
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "verified-client")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "verified-secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "verified-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402
from support import move_calendar  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.models import Medicine  # noqa: E402

NOVEMBER = date(2026, 11, 10)


class VerifiedVatReturn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        move_calendar(NOVEMBER)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        before = {key: os.environ.get(key) for key in ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD")}
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "admin12345"
        try:
            with SessionLocal() as db:
                seed_database(db)
                medicine = Medicine(name_en="VAT-MED", name_ar="د", barcode="6221031000139",
                                    purchase_price=100, selling_price=200, min_stock=0)
                db.add(medicine)
                db.flush()
                self.medicine = medicine.id
                db.commit()
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
        self.assertEqual(login.status_code, 200, f"the owner login failed: {login.status_code} {login.text}")
        self.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        status, opened = self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})
        self.assertEqual(status, 200, f"opening the shift failed: {status} {opened}")
        status, supplier = self.call("POST", "/api/suppliers", {
            "name_en": "VERIFIED VAT Supplier", "name_ar": "مورد", "phone": "01000000111"})
        self.assertEqual(status, 200, f"creating the supplier failed: {status} {supplier}")
        self.supplier = supplier["id"]
        status, customer = self.call("POST", "/api/customers", {
            "name_en": "VERIFIED VAT Buyer", "name_ar": "عميل", "phone": "01000000222",
            "address": "شارع الجمهورية، الإسماعيلية"})
        self.assertEqual(status, 200, f"creating the customer failed: {status} {customer}")
        self.customer = customer["id"]
        self.batch = self.receive_with_input_vat()

    def call(self, method, path, body=None):
        r = self.client.request(method, path, json=body, headers=self.h)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def receive_with_input_vat(self, tax=140.0, quantity=10, unit_cost=100.0, batch_number="VB1"):
        """One received order: 10 boxes at 100.00 net, 140.00 of input VAT on the invoice."""
        status, po = self.call("POST", "/api/purchases", {
            "supplier_id": self.supplier, "branch_id": 1, "tax_amount": tax,
            "items": [{"medicine_id": self.medicine, "quantity_ordered": quantity, "unit_cost": unit_cost}]})
        self.assertEqual(status, 200, f"creating the purchase order failed: {status} {po}")
        with SessionLocal() as db:
            item_id = db.execute(text(f"SELECT id FROM purchase_order_items WHERE purchase_order_id={po['id']}")).scalar()
        status, received = self.call("POST", f"/api/purchases/{po['id']}/receive", {
            "items": [{"item_id": item_id, "quantity_received": quantity,
                       "batch_number": batch_number, "expiry_date": "2028-01-01"}]})
        self.assertEqual(status, 200, f"receiving the purchase order failed: {status} {received}")
        with SessionLocal() as db:
            return db.execute(text(f"SELECT id FROM medicine_batches WHERE batch_number='{batch_number}'")).scalar()

    def sell(self, quantity=2):
        status, sale = self.call("POST", "/api/sales", {
            "branch_id": 1, "customer_id": self.customer, "tax_rate": 14.0, "payment_method": "cash",
            "amount_paid": 200.0 * quantity * 1.14,
            "items": [{"medicine_id": self.medicine, "quantity": quantity, "unit": "box"}]})
        self.assertEqual(status, 200, f"the sale failed: {status} {sale}")
        with SessionLocal() as db:
            item_id = db.execute(text(f"SELECT id FROM sale_items WHERE sale_id={sale['id']}")).scalar()
        return sale["id"], item_id

    def vat(self):
        status, data = self.call("GET", "/api/reports/vat?month=2026-11")
        self.assertEqual(status, 200, f"reading the VAT report failed: {status} {data}")
        return data

    def ledger_2100(self):
        status, tb = self.call("GET", "/api/ledger/trial-balance?date_from=2026-11-01&date_to=2026-11-30")
        self.assertEqual(status, 200, f"reading the trial balance failed: {status} {tb}")
        row = next((a for a in (tb.get("accounts") or []) if str(a.get("code")) == "2100"), None)
        self.assertIsNotNone(row, f"account 2100 has no row in the month: {tb.get('accounts')}")
        return row

    # ---------------------------------------------------------------- the rules
    def test_the_return_lands_on_the_ledgers_own_vat_account(self):
        """A taxed sale, an invoice-linked return, input VAT on a purchase, and a supplier return, all in one month."""
        sale_id, sale_item = self.sell(2)
        status, ret = self.call("POST", f"/api/sales/{sale_id}/returns", {
            "items": [{"sale_item_id": sale_item, "quantity": 1, "unit": "box"}],
            "refund_method": "cash", "reason": "مرتجع اختبار"})
        self.assertEqual(status, 200, f"the invoice-linked return failed: {status} {ret}")
        self.assertEqual(round(float(ret["tax_amount"]), 2), 28.00,
                         f"the invoice-linked return carried {ret['tax_amount']} of tax, expected 28.00")
        status, supplier_return = self.call("POST", f"/api/suppliers/{self.supplier}/returns", {
            "batch_id": self.batch, "quantity": 2, "unit": "box", "reason": "مرتجع للمورد"})
        self.assertEqual(status, 200, f"the supplier return failed: {status} {supplier_return}")

        vat = self.vat()
        self.assertEqual(round(float(vat["tax_collected"]), 2), 56.00, f"tax_collected: {vat}")
        self.assertEqual(round(float(vat["tax_refunded"]), 2), 28.00, f"tax_refunded: {vat}")
        self.assertEqual(round(float(vat["input_vat"]), 2), 112.00,
                         f"input_vat: {vat['input_vat']}, expected 140.00 minus the supplier return's 28.00")
        row = self.ledger_2100()
        # 2100 is a liability: debit is input VAT and returns, credit is output VAT and the supplier credit note
        ledger_net_payable = round(float(row["credit"]) - float(row["debit"]), 2)
        self.assertEqual(round(float(vat["net_vat_payable"]), 2), ledger_net_payable,
                         f"the return says {vat['net_vat_payable']} and the ledger says {ledger_net_payable}")

    # #2074 is fixed on main (the generic return carries its tax and reverses it), so this is a normal passing test
    # now; the expectedFailure marker is what turned it into "unexpected success" the moment the fix landed.
    def test_2074_a_return_without_an_invoice_still_reverses_the_vat(self):
        """#2074: `POST /api/returns` refunds the net only, so the customer gets 28.00 less and the VAT stays owed."""
        self.sell(2)
        status, ret = self.call("POST", "/api/returns", {
            "items": [{"medicine_id": self.medicine, "quantity": 1, "unit": "box"}],
            "refund_method": "cash", "reason": "مرتجع من غير فاتورة"})
        self.assertEqual(status, 200, f"the generic return failed: {status} {ret}")
        self.assertEqual(round(float(ret["tax_amount"]), 2), 28.00,
                         f"#2074: the generic return carried {ret['tax_amount']} of tax, expected 28.00")
        self.assertEqual(round(float(ret["refund_amount"]), 2), 228.00,
                         f"#2074: the customer got {ret['refund_amount']} back, expected 228.00")
        self.assertEqual(round(float(self.vat()["tax_refunded"]), 2), 28.00,
                         f"#2074: tax_refunded is {self.vat()['tax_refunded']}, so the closed month still owes the VAT")

    @unittest.expectedFailure
    def test_2075_an_expense_can_carry_input_vat(self):
        """#2075: `ExpenseCreate` has no tax field, so VAT paid on utilities lands in the expense and never in 2100."""
        status, created = self.call("POST", "/api/finance/expenses", {
            "branch_id": 1, "category": "utilities", "description": "كهرباء عليها ضريبة",
            "amount": 1000.0, "tax_amount": 140.0, "payment_method": "bank_transfer"})
        self.assertEqual(status, 200, f"recording the expense failed: {status} {created}")
        row = self.ledger_2100()
        self.assertEqual(round(float(row["debit"]), 2), 280.00,
                         f"#2075: 2100 carries {row['debit']} of input VAT (140.00 purchase + 140.00 expense expected)")


if __name__ == "__main__":
    unittest.main()
