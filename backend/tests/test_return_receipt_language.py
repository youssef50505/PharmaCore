"""The return receipt in the language it was asked for (#1768).

A customer who brings something back in an Egyptian shop is handed a credit note. It has to be Arabic when Arabic
is asked for, with Arabic-Indic digits per the printed-document rule (`app/shared/print_format.py`), and English
when English is. Before the fix the route took no language at all, so `?lang=ar` answered the English file byte
for byte, and the shop's `default_language` was ignored the same way.

The document itself is asserted, not only the bytes: `return_receipt_document` is the shape the PDF is built from
(the same pattern as `statement_document_rows` and `closing_export_rows`), so a test can read the words and the
figures without parsing a PDF.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retlang_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retlang.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import joinedload  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleReturn, SaleReturnItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared import pdf  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402
from support import login_headers  # noqa: E402

ARABIC_LETTER = re.compile(r"[\u0600-\u06FF]")
ARABIC_DIGIT = re.compile(r"[\u0660-\u0669]")


class ReturnReceiptLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            self.med_id = med.id
            med.selling_price = 100.0
            db.commit()
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 200,
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, sale.status_code, sale.text)
        self.sale = sale.json()
        ret = self.c.post(f"/api/sales/{self.sale['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": self.sale["items"][0]["id"], "quantity": 1}], "reason": "one back"})
        self.assertEqual(200, ret.status_code, ret.text)
        self.ret = ret.json()
        self.assertEqual(100.0, float(self.ret["refund_amount"]))

    def receipt(self, query=""):
        return self.c.get(f"/api/returns/{self.ret['id']}/receipt/pdf{query}", headers=self.h)

    def document(self, lang):
        """The return receipt's words and figures, the shape the PDF is built from."""
        build = getattr(pdf, "return_receipt_document", None)
        self.assertIsNotNone(build, "the return receipt builder has no language-aware document (#1768)")
        with SessionLocal() as db:
            ret = (db.query(SaleReturn)
                   .options(joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
                   .filter(SaleReturn.id == self.ret["id"]).first())
            return build(ret, get_settings_dict(db), lang)

    def test_the_arabic_receipt_is_not_the_english_one(self):
        english, arabic = self.receipt(), self.receipt("?lang=ar")
        self.assertEqual(200, english.status_code, english.text)
        self.assertEqual(200, arabic.status_code, arabic.text)
        self.assertTrue(english.content.startswith(b"%PDF"))
        self.assertTrue(arabic.content.startswith(b"%PDF"))
        self.assertNotEqual(english.content, arabic.content,
                            "?lang=ar answered the English receipt byte for byte")

    def test_the_arabic_document_speaks_arabic_with_arabic_digits(self):
        doc = self.document("ar")
        self.assertTrue(ARABIC_LETTER.search(doc["title"]), f"title is not Arabic: {doc['title']!r}")
        self.assertTrue(all(ARABIC_LETTER.search(h) for h in doc["headers"]),
                        f"headers are not all Arabic: {doc['headers']!r}")
        labels = [row[4] for row in doc["rows"] if row[4]]
        self.assertTrue(labels and all(ARABIC_LETTER.search(lab) for lab in labels),
                        f"a row label is not Arabic: {labels!r}")
        money = [cell for row in doc["rows"] for cell in row[5:]]
        self.assertTrue(money and all(ARABIC_DIGIT.search(cell) for cell in money),
                        f"a figure is not Arabic-Indic: {money!r}")
        self.assertNotIn("100.00", " ".join(money), "the Arabic receipt printed a Latin figure")

    def test_english_stays_english(self):
        doc = self.document("en")
        self.assertEqual("Return Receipt", doc["title"])
        self.assertEqual(["Medicine", "Batch", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"], doc["headers"])
        money = [cell for row in doc["rows"] for cell in row[5:]]
        self.assertTrue(any("100.00" in cell for cell in money), f"the English receipt lost its figure: {money!r}")

    def test_the_tax_lines_1802_adds_are_labelled_in_both_languages(self):
        """#1802 prints Net and VAT above the refund total (#1767). Both words exist in both tables, or the Arabic
        credit note would print the tax in English - the same defect this test file was written for."""
        tables = pdf._RETURN_RECEIPT_LABELS
        for key in ("net", "vat"):
            self.assertIn(key, tables["en"], f"{key} has no English label")
            self.assertIn(key, tables["ar"], f"{key} has no Arabic label")
            self.assertTrue(ARABIC_LETTER.search(tables["ar"][key]), f"{key} is not Arabic: {tables['ar'][key]!r}")
        self.assertEqual("VAT", tables["en"]["vat"])

    def test_the_arabic_receipt_names_the_medicine_in_arabic(self):
        doc = self.document("ar")
        with SessionLocal() as db:
            med = db.query(Medicine).filter(Medicine.id == self.med_id).one()
            arabic_name = med.name_ar
        self.assertTrue(arabic_name, "the seed medicine has no Arabic name to check")
        self.assertIn(arabic_name, [row[0] for row in doc["rows"]],
                      f"the Arabic receipt named the medicine in English: {[row[0] for row in doc['rows']]!r}")

    def test_the_shops_default_language_is_honoured(self):
        saved = self.c.put("/api/settings", headers=self.h, json={"settings": {"default_language": "ar"}})
        self.assertEqual(200, saved.status_code, saved.text)
        default, asked = self.receipt(), self.receipt("?lang=ar")
        self.assertEqual(200, default.status_code, default.text)
        self.assertNotEqual(self.receipt("?lang=en").content, default.content,
                            "a shop set to Arabic printed the English receipt")
        # reportlab stamps every build with a fresh /ID pair and the wall clock, so two prints of the same words are
        # never byte-identical - and two prints a second apart differ only in that clock, which made this test pass or
        # fail depending on how long the first one took. Take the volatile tokens out and the two Arabic papers have
        # to match exactly.
        def without_document_id(paper: bytes) -> bytes:
            paper = re.sub(rb"/ID\s*\[<[0-9a-fA-F]+>\s*<[0-9a-fA-F]+>\]", b"/ID []", paper)
            return re.sub(rb"/(?:Creation|Mod)Date\s*\([^)]*\)", b"/Date ()", paper)

        self.assertEqual(without_document_id(asked.content), without_document_id(default.content),
                         "the shop's default language and an explicit ?lang=ar printed two different receipts")


if __name__ == "__main__":
    unittest.main()
