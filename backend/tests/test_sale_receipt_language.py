"""The sale receipt answers in the language it is asked for (#1828).

Three requests for the same receipt - no language, ?lang=en, ?lang=ar - came back byte for byte identical, so a
pharmacy that prints Arabic paper handed the customer an English receipt and had no way to ask for anything else.
The return receipt already resolves a language (query, then settings.default_language, then English); the sale
receipt follows the same pattern, and both print their dates and sums through app/shared/print_format.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_lang_"))
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "id")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.pdf import build_sale_receipt_pdf, sale_receipt_document  # noqa: E402

SETTINGS = {
    "eta_enabled": "true", "eta_start_at": "2026-01-01T00:00:00", "tax_number": "EG-774-552-901",
    "pharmacy_name_en": "PharmaCore Care Pharmacy", "pharmacy_name_ar": "صيدلية الاختبار",
    "eta_pos_serial": "POS-1", "eta_branch_code": "0", "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia", "eta_branch_street": "Main street", "eta_branch_building": "12",
    "default_language": "en",
}
WHEN = datetime(2026, 1, 15, 14, 30, 0)


def item(i=1, qty=2, price=50.0, line_total=100.0):
    med = SimpleNamespace(egs_tax_code="EG-100001-0001", barcode="6221234567890", name_en="Panadol", name_ar="بنادول")
    return SimpleNamespace(
        id=i, medicine_id=100 + i, medicine=med, medicine_name_en="Panadol", medicine_name_ar="بنادول",
        quantity=qty, unit="box", unit_price=price, line_total=line_total, discount_amount=0.0,
        batch_number="B-1", units_per_box=1, unit_qty=qty,
    )


def sale(**over):
    base = dict(
        id=1, invoice_number="INV-1", branch_id=1, items=[item()], subtotal=100.0, discount_amount=0.0,
        tax_amount=14.0, total_amount=114.0, payment_method="cash", status="completed", order_type="pickup",
        customer_name="", customer_phone="", customer=None, created_at=WHEN,
        branch=SimpleNamespace(id=1, address="12 Main street, Ismailia", eta_branch_code="0", eta_pos_serial="POS-1"),
        eta_uuid="", eta_branch_code="0", eta_pos_serial="POS-1", buyer_national_id="",
        buyer_registration_number="", eta_status="", amount_paid=114.0, change_amount=0.0, wallet_fee=0.0,
        payments=[], loyalty_points_earned=0, loyalty_points_redeemed=0,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _paper_text(pdf: bytes) -> str:
    """What a person reads off the paper: the text layer when pdftotext is on the machine, else the ToUnicode map.

    The words and their order, not the bytes. A PDF trailer carries a serial (/ID) that reportlab stamps per build,
    and the receipt route builds a fresh document per request, so two renders of the same paper differ there and a
    byte-for-byte comparison loses at random - on the CI shards it lost twice in a row while passing locally.
    """
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
            fh.write(pdf)
            path = fh.name
        try:
            return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
        finally:
            os.unlink(path)
    return "".join(_cmap_destinations(pdf))


def _cmap_destinations(pdf: bytes) -> list:
    """Every character the PDF's ToUnicode maps point at (what a copy or a screen reader gets back)."""
    found: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        try:
            body = zlib.decompress(match.group(1)).decode("latin-1")
        except zlib.error:
            continue
        if "beginbfchar" not in body:
            continue
        for block in re.findall(r"beginbfchar(.*?)endbfchar", body, re.S):
            for _src, dst in re.findall(r"<([0-9A-Fa-f]{2})>\s*<([0-9A-Fa-f]+)>", block):
                found.append(bytes.fromhex(dst).decode("utf-16-be", errors="replace"))
    return found


def test_the_arabic_document_speaks_arabic_and_prints_the_paper_formats():
    doc = sale_receipt_document(sale(), SETTINGS, "ar")
    assert doc["lang"] == "ar"
    assert doc["headers"] == ["الصنف", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"]
    assert "إيصال بيع" in doc["title"]
    assert doc["rows"][0][0] == "بنادول"  # the Arabic name, not the English one
    # print_format: day/month/year and Arabic-Indic digits on the paper, Arabic money separators
    assert "١٥/٠١/٢٠٢٦" in doc["subtitle"], doc["subtitle"]
    assert any("١١٤٫٠٠" in cell for row in doc["rows"] for cell in row), doc["rows"]


def test_the_english_document_is_unchanged():
    doc = sale_receipt_document(sale(), SETTINGS, "en")
    assert doc["headers"] == ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"]
    assert "Sales Receipt" in doc["title"]
    assert doc["rows"][0][0] == "Panadol"
    # print_format's paper date is day/month/year in both languages: 2026-01-15 was the old ISO format, and the
    # house rule for paper is one shape (see app/shared/print_format.py)
    assert "15/01/2026 14:30" in doc["subtitle"], doc["subtitle"]
    assert any("114.00" in cell for row in doc["rows"] for cell in row)


def test_the_arabic_pdf_differs_from_the_english_one_and_reads_back_as_arabic():
    ar = build_sale_receipt_pdf(sale(), SETTINGS, lang="ar")
    en = build_sale_receipt_pdf(sale(), SETTINGS, lang="en")
    assert ar.startswith(b"%PDF") and en.startswith(b"%PDF")
    assert ar != en, "the receipt ignored the language it was built for (#1828)"
    # The shaper must hand Arabic letters back, not the presentation forms it draws with: before the ToUnicode map
    # was pointed at the logical characters, anything that read the paper's text got U+FEFB and friends.
    shaped = [ch for ch in _cmap_destinations(ar) if "\ufe70" <= ch <= "\ufeff" or "\ufb50" <= ch <= "\ufdff"]
    assert not shaped, f"{len(shaped)} characters come back as presentation forms, e.g. {shaped[:5]!r}"
    # and the words a person reads off the paper, through the extractor a person would use
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
            fh.write(ar)
            path = fh.name
        try:
            text = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
        finally:
            os.unlink(path)
        assert "إيصال بيع" in text, text[:300]
        assert "الصنف" in text, text[:300]
        assert "Medicine" not in text


class ReceiptLanguageRoute(unittest.TestCase):
    """The endpoint: ?lang=ar is honoured, an unknown language is refused, and the settings default decides the rest."""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from app.core.database import Base, SessionLocal, engine
        from app.main import app
        from app.models import Medicine
        from app.modules.platform.seed import seed_database
        import support

        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.med_id = (db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "")
                          .order_by(Medicine.id).first().id)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = support.login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert opened.status_code == 200, opened.text
        made = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert made.status_code == 200, made.text
        cls.sale_id = made.json()["id"]
        cls.engine = engine

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def _pdf(self, query=""):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf{query}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual("application/pdf", r.headers["content-type"])
        return r.content

    def test_the_receipt_answers_in_the_language_it_is_asked_for(self):
        plain, english, arabic = self._pdf(), self._pdf("?lang=en"), self._pdf("?lang=ar")
        # the words, not the bytes: the trailer's /ID is a per-build serial, and comparing raw bytes made this test
        # lose at random on the CI shards (2d8b4e96, shard 3, SQLite and Postgres) over a field the customer never sees
        self.assertEqual(_paper_text(plain), _paper_text(english))  # the seeded default_language is English
        self.assertNotEqual(_paper_text(english), _paper_text(arabic),
                            "?lang=ar returned the English receipt word for word (#1828)")
        self.assertIn("Panadol", _paper_text(english))  # the comparison is not between two empty sheets
        self.assertTrue(set("الصنف") <= set(_cmap_destinations(arabic)))
        self.assertTrue(set("Medicine") <= set(_cmap_destinations(english)))

    def test_a_language_the_paper_cannot_speak_is_refused(self):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf?lang=fr", headers=self.h)
        self.assertEqual(422, r.status_code, r.text)


if __name__ == "__main__":
    unittest.main()
