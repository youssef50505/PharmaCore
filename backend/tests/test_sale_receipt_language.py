"""The sale receipt answers in the language it is asked for: `?lang=ar` is an Arabic receipt, not an English one
with Arabic item names inside it.

An Arabic pharmacy printed an English paper: the builder had no language at all, every header was a Latin string,
and the Arabic cells went through DejaVuSans, which has no Arabic glyphs. The receipt now takes a `lang`, the
pharmacy's own `default_language` decides when the request says nothing, and the Arabic paper is set in Amiri.

The proof reads the text back out of the PDF, not the picture: the paper has to carry the Arabic title, the Arabic
headers, the medicine's own Arabic name and the customer's, and not one NUL byte (a glyph with no character used to
be written as \\x00 and vanished from the text). Isolated temporary SQLite.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_lang_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lang.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def set_setting(key, value):
    with SessionLocal() as db:
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row:
            row.value = value
        else:
            db.add(SystemSetting(key=key, value=value))
        db.commit()


def setting(key):
    with SessionLocal() as db:
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        return row.value if row else None


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed in this image")
class ReceiptLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="ARABIC-RECEIPT-MED", name_ar="صنف الإيصال العربي", barcode="LNG-MED-01",
                           purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LNG-B1", quantity=50,
                                 loose_units=0, initial_quantity=50, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cust = Customer(name_en="EN CUSTOMER", name_ar="عميل الإيصال", phone="01000000099")
            db.add(cust)
            db.commit()
            cls.med_id, cls.customer_id = med.id, cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.sale = cls.make_sale()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def make_sale(cls):
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "customer_id": cls.customer_id,
            "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert r.status_code == 200, r.text
        body = r.json()
        return body.get("sale", body)

    def paper(self, query=""):
        return self.paper_of(self.sale, query)

    def paper_of(self, sale, query=""):
        r = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf{query}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        pdf = TMP / "receipt.pdf"
        pdf.write_bytes(r.content)
        return subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout

    def test_the_arabic_receipt_is_arabic_all_the_way_down(self):
        text = self.paper("?lang=ar")
        # the title, a header and the row labels come from the Arabic template, not from Latin strings
        self.assertIn("إيصال بيع", text)
        self.assertIn("الصنف", text)
        self.assertIn("العميل", text)
        # the medicine name and the customer name are their own Arabic fields, not the English ones
        self.assertIn("صنف الإيصال العربي", text)
        self.assertIn("عميل الإيصال", text)
        self.assertNotIn("ARABIC-RECEIPT-MED", text)
        self.assertNotIn("EN CUSTOMER", text)
        # a glyph with no character used to be written as a NUL and disappeared from the text
        self.assertNotIn("\x00", text)

    def test_the_arabic_receipt_has_no_english_values_left_in_it(self):
        text = self.paper("?lang=ar")
        # the payment rail and the status are words on the paper, not the codes stored behind them
        self.assertIn("نقدي", text)
        self.assertIn("مكتمل", text)
        self.assertNotIn("CASH", text)
        self.assertNotIn("COMPLETED", text)
        # the unit is Arabic, and the amount keeps one currency for the whole paper
        self.assertIn("علبة", text)
        self.assertNotIn("box", text)
        self.assertNotIn("EGP", text)
        # the currency is ج.م, which bidi marks split in the extracted text, so compare without them
        flat = "".join(c for c in text if c not in "\u202a\u202b\u202c\u200e\u200f")
        self.assertIn("ج.م", flat)
        # paid and change sit on their own rows: a label that reads paid-then-change cannot contradict its figures
        self.assertIn("المدفوع", text)
        self.assertIn("الباقي", text)
        self.assertNotIn("10000.00 / 9900.00", text)
        # the e-invoice warning leads with Arabic on an Arabic paper
        self.assertLess(text.index("مقفول من الإعدادات"), text.index("NOT an e-receipt"))

    def test_the_english_receipt_is_unchanged(self):
        text = self.paper("?lang=en")
        self.assertIn("Sales Receipt", text)
        self.assertIn("Medicine", text)
        self.assertIn("Customer", text)
        self.assertIn("ARABIC-RECEIPT-MED", text)
        self.assertNotIn("إيصال بيع", text)

    def test_the_pharmacy_setting_decides_when_the_request_says_nothing(self):
        before = setting("default_language")
        try:
            set_setting("default_language", "ar")
            self.assertIn("إيصال بيع", self.paper())
            set_setting("default_language", "en")
            self.assertNotIn("إيصال بيع", self.paper())
        finally:
            set_setting("default_language", before or "en")

    def test_the_shop_tax_number_and_phone_are_printed_when_they_are_set(self):
        for query in ("?lang=ar", "?lang=en"):
            text = self.paper(query)
            self.assertIn("EG-774-552-901", text)
            self.assertIn("19011", text)

    def test_an_empty_tax_number_prints_no_label_at_all(self):
        """A shop with no number prints no label, rather than an empty one.

        The sale is issued while the setting is empty: the identity is frozen with the sale (#2245), so clearing the
        setting after a sale no longer changes that sale's paper. That case - a sale that keeps the number it was
        issued with - is test_the_sale_receipt_keeps_the_identity_it_was_issued_with in
        test_frozen_document_identity_2245_2462.py.
        """
        before = setting("tax_number")
        try:
            set_setting("tax_number", "")
            sale = self.make_sale()
            text = self.paper_of(sale, "?lang=ar")
            self.assertNotIn("الرقم الضريبي", text)
            self.assertNotIn("EG-774-552-901", text)
        finally:
            set_setting("tax_number", before or "")

    def test_the_return_slip_carries_the_same_shop_line(self):
        sale = self.make_sale()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "test"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get(f"/api/returns/{r.json()['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        pdf = TMP / "return.pdf"
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        self.assertIn("EG-774-552-901", text)
        self.assertIn("19011", text)

    def test_a_language_that_is_not_offered_is_refused(self):
        r = self.c.get(f"/api/sales/{self.sale['id']}/receipt/pdf?lang=fr", headers=self.h)
        self.assertEqual(r.status_code, 422, r.text)


class TheProofToolIsOnTheRunner(unittest.TestCase):
    """A skipped proof is not a proof: on CI a missing pdftotext has to fail the run, not quietly skip it."""

    def test_the_runner_can_read_text_out_of_a_pdf(self):
        if not os.environ.get("CI"):
            self.skipTest("a developer machine may not have poppler; the runner must")
        self.assertIsNotNone(shutil.which("pdftotext"),
                             "pdftotext is missing on the runner: every receipt text test would skip instead of run")


if __name__ == "__main__":
    unittest.main()
