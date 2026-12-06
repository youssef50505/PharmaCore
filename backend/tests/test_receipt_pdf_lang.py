"""The receipt PDF speaks the till's language.

`GET /api/sales/{id}/receipt/pdf?lang=ar` used to answer with the English receipt, byte for byte, because the route had
no `lang` parameter at all: FastAPI dropped the query parameter and the builder was English only. The Arabic receipt
existed in the browser print path alone, so a customer on an Arabic till walked out with an English paper.

These tests hold both receipt routes to the language they are asked for, and hold the label table complete so a row
added later cannot ship as English on an Arabic receipt.
"""
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receiptlang_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'receiptlang.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import joinedload  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared import pdf  # noqa: E402

_PDF_ID = re.compile(rb"/ID\s*\[[^\]]*\]")


def same_document(a: bytes, b: bytes) -> bool:
    """Whether two PDF builds are the same document.

    Every PDF carries its own document ID (`/ID [<hex><hex>]`), stamped per build and different every time. Comparing
    the raw bytes of two builds of one receipt therefore fails at random, on a test that is right about everything
    except those 32 hex characters. The ID is normalised here so the comparison is about the receipt."""
    return _PDF_ID.sub(b"/ID [<id>]", a) == _PDF_ID.sub(b"/ID [<id>]", b)


class ReceiptLanguage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            med = Medicine(name_en="Panadol", name_ar="بانادول", barcode="LANG-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=25, selling_price=36.50)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LG-1", quantity=20, loose_units=0,
                                 purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200
        sale = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": cls.med_id, "quantity": 1, "unit": "box"}]})
        assert sale.status_code == 200, sale.text
        cls.sale_id = sale.json()["id"]
        cls.item_id = None
        with SessionLocal() as db:
            cls.item_id = db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id == cls.sale_id).one().items[0].id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def receipt(self, lang=None, sale_id=None):
        url = f"/api/sales/{sale_id or self.sale_id}/receipt/pdf"
        return self.c.get(url if lang is None else f"{url}?lang={lang}", headers=self.h)

    def test_the_arabic_receipt_is_a_different_document(self):
        english, arabic = self.receipt("en"), self.receipt("ar")
        self.assertEqual(english.status_code, 200, english.text[:300])
        self.assertEqual(arabic.status_code, 200, arabic.text[:300])
        self.assertEqual(english.headers["content-type"], "application/pdf")
        self.assertFalse(same_document(arabic.content, english.content),
                         "lang=ar returned the English receipt: the PDF path ignores the language it was asked for")

    def test_the_default_is_still_english_for_every_existing_caller(self):
        self.assertTrue(same_document(self.receipt().content, self.receipt("en").content),
                        "no lang must render exactly the English receipt")

    def test_the_document_id_is_not_a_difference(self):
        # the exact shape of the CI failure: two builds of one receipt whose bytes differ only in the PDF's own ID
        a = b"%PDF-1.4 body /ID \n[<59dab2fcd480e2e198b394265d6a2c4b><59dab2fcd480e2e198b394265d6a2c4b>] tail"
        b = a.replace(b"59dab2fcd480e2e198b394265d6a2c4b", b"867ba6357e4021b3f0f0980d2f5cd0b1")
        self.assertNotEqual(a, b, "the raw bytes do differ - this is what made the test fail at random")
        self.assertTrue(same_document(a, b))

    def test_two_builds_of_one_receipt_are_the_same_document(self):
        # the property the comparison above relies on: same sale, same language, same paper
        self.assertTrue(same_document(self.receipt("en").content, self.receipt("en").content))

    def test_a_language_the_receipt_cannot_speak_is_refused(self):
        self.assertEqual(self.receipt("fr").status_code, 422)

    def make_return(self) -> int:
        """One tablet back off the box: enough to have a return receipt, inside the allowance of the one box sold."""
        ret = self.c.post(f"/api/sales/{self.sale_id}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": self.item_id, "quantity": 1, "unit": "tablet"}]})
        self.assertEqual(ret.status_code, 200, ret.text)
        return ret.json()["id"]

    def test_the_return_receipt_takes_the_language_too(self):
        ret_id = self.make_return()
        english = self.c.get(f"/api/returns/{ret_id}/receipt/pdf?lang=en", headers=self.h)
        arabic = self.c.get(f"/api/returns/{ret_id}/receipt/pdf?lang=ar", headers=self.h)
        self.assertEqual(english.status_code, 200, english.text[:300])
        self.assertEqual(arabic.status_code, 200, arabic.text[:300])
        self.assertFalse(same_document(arabic.content, english.content),
                         "lang=ar returned the English return receipt")

    def test_every_label_the_sale_receipt_prints_has_an_arabic_entry(self):
        with SessionLocal() as db:
            sale = db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id == self.sale_id).one()
            rows = pdf._sale_receipt_rows(sale, "en")
            headers = ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"]
        at = len(headers) - 2
        missing = []
        for label in [r[at] for r in rows if r[at] and not any(r[:at])] + headers:
            if label.startswith("Insurer share"):  # the dynamic part is the company name
                label = "Insurer share"
            if label not in pdf._AR:
                missing.append(label)
        self.assertEqual(missing, [], f"these receipt labels have no Arabic entry: {missing}")

    def test_every_label_the_return_receipt_prints_has_an_arabic_entry(self):
        with SessionLocal() as db:
            ret = db.query(SaleReturn).filter(SaleReturn.id == self.make_return()).one()
            rows = pdf._return_receipt_rows(ret, "en")
            headers = ["Medicine", "Batch", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"]
        # the return voucher carries the batch column the sale line records, so the label sits one column further
        # left than on the sale receipt: read the label column off the headers rather than hard-coding it
        at = len(headers) - 2
        missing = [label for label in [r[at] for r in rows if r[at] and not any(r[:at])] + headers
                   if label not in pdf._AR]
        self.assertEqual(missing, [], f"these return receipt labels have no Arabic entry: {missing}")

    def test_the_arabic_rows_carry_arabic_labels_and_units(self):
        with SessionLocal() as db:
            sale = db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id == self.sale_id).one()
            rows_en = pdf._sale_receipt_rows(sale, "en")
            rows_ar = pdf._sale_receipt_rows(sale, "ar")
        total_en = [r for r in rows_en if r[3] == "TOTAL"][0]
        total_ar = [r for r in rows_ar if r[3] == "الإجمالي"][0]
        self.assertEqual(total_en[4], total_ar[4], "the Arabic receipt changed the money")
        self.assertIn("علبة", rows_ar[0][2], "the unit must be spelled in Arabic on the Arabic receipt")
        self.assertEqual(rows_ar[0][0], "بانادول", "the Arabic receipt names the medicine in Arabic")
        self.assertEqual(rows_en[0][0], "Panadol")


class ReceiptDate(unittest.TestCase):
    """A date is a machine-ordered token: day/month/year in both languages, Arabic-Indic digits in Arabic."""

    def test_english_reads_day_month_year(self):
        self.assertEqual(pdf.receipt_date(datetime(2026, 12, 6, 21, 30), "en"), "06/12/2026 21:30")

    def test_arabic_reads_day_month_year_in_arabic_indic_digits(self):
        # the isolate keeps the groups in day-month-year order inside a right-to-left paragraph; without it the
        # paragraph reverses them and 06/12/2026 prints as 2026/12/06 (the year on the left)
        self.assertEqual(pdf.receipt_date(datetime(2026, 12, 6, 21, 30), "ar"),
                         "\u2066٠٦/١٢/٢٠٢٦\u2069 ٢١:٣٠")

    def test_the_arabic_date_starts_with_the_day(self):
        day = pdf.receipt_date(datetime(2026, 12, 6, 21, 30), "ar").split("/")[0]
        self.assertTrue(day.endswith("٠٦"), f"the first group must be the day, got {day!r}")

    def test_amounts_use_arabic_indic_digits(self):
        self.assertEqual(pdf.ar_digits("36.50"), "٣٦.٥٠")
        self.assertEqual(pdf.ar_digits("EGP 1,234.00"), "EGP ١,٢٣٤.٠٠")


if __name__ == "__main__":
    unittest.main()
