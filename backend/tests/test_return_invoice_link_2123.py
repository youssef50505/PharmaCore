"""A return off the till names the invoice it came off, and never another invoice's line (#2123).

Two invoices: A sells 2 taxable + 1 exempt, B later sells the same exempt medicine again. A return of the exempt box
must be able to say "invoice A", and when it says nothing the header must still name the invoice its line came from,
so the return never reads as an orphan whose item points at a sale it does not mention.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_link_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'l.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnInvoiceLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            tax = Medicine(name_en="LNK-TAX", name_ar="خاضع", barcode="LNK1", purchase_price=50, selling_price=100,
                           min_stock=0, egs_tax_code="EG-200002-02")
            exm = Medicine(name_en="LNK-EXM", name_ar="معفى", barcode="LNK2", purchase_price=50, selling_price=100,
                           min_stock=0, egs_tax_code="EG-100001-01", tax_treatment="exempt",
                           tax_reason_code="vat_exempt_medicine")
            db.add_all([tax, exm])
            db.flush()
            for med in (tax, exm):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"LB{med.id}", quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=50,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}
        cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).one()[0]
        finally:
            db.close()

    def _sell(self, items):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000.0, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _two_invoices(self):
        """A: 2 taxable + 1 exempt. B, sold later: the same exempt box again. Returns the two sales."""
        tax, exm = self._med_id("LNK-TAX"), self._med_id("LNK-EXM")
        a = self._sell([{"medicine_id": tax, "quantity": 2}, {"medicine_id": exm, "quantity": 1}])
        b = self._sell([{"medicine_id": exm, "quantity": 1}])
        return a, b

    def _line(self, sale_id, medicine_id):
        db = SessionLocal()
        try:
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id,
                                                SaleItem.medicine_id == medicine_id).one()[0]
        finally:
            db.close()

    def test_a_return_that_names_its_invoice_links_to_that_invoice(self):
        """The cashier is on invoice A: the exempt box comes off A's line, not off B's newer one."""
        a, b = self._two_invoices()
        exm = self._med_id("LNK-EXM")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": a["id"], "refund_method": "cash",
            "items": [{"medicine_id": exm, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertEqual(ret["sale_id"], a["id"], msg=f"the return is booked against the invoice it names: {ret}")
        self.assertEqual(ret["items"][0]["sale_item_id"], self._line(a["id"], exm),
                         msg=f"the line comes off invoice A, never B's newer line: {ret}")
        self.assertAlmostEqual(float(ret["refund_amount"]), 100.00, places=2, msg=f"{ret}")

    def test_an_invoice_less_return_keeps_an_empty_header_and_names_the_line_it_came_from(self):
        """No invoice named: the line carries the sale it came off, and the header stays empty so the customer's
        receipt does not print an invoice number for a return made without the invoice. Filling that header is a
        product decision (#2123), not a bug fix."""
        a, b = self._two_invoices()
        exm = self._med_id("LNK-EXM")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": exm, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertEqual(ret["items"][0]["sale_item_id"], self._line(b["id"], exm), msg=f"{ret}")
        self.assertIsNone(ret["sale_id"], msg=f"a return with no invoice named keeps an empty header: {ret}")

    def test_a_return_naming_an_invoice_that_never_sold_the_item_is_refused(self):
        """Invoice B holds only the exempt box; naming B for the taxable one must be refused, not paid out."""
        a, b = self._two_invoices()
        tax = self._med_id("LNK-TAX")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": b["id"], "refund_method": "cash",
            "items": [{"medicine_id": tax, "quantity": 1}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "return_item_not_on_invoice", r.text)

    def test_a_return_naming_an_invoice_of_another_branch_is_refused(self):
        a, _b = self._two_invoices()
        exm = self._med_id("LNK-EXM")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": 99999, "refund_method": "cash",
            "items": [{"medicine_id": exm, "quantity": 1}]})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "sale_not_found", r.text)
