"""GS1 parsing must honor the same digit rule as the barcode lookup: Arabic-Indic digits never strand a medicine.

A pharmacist who types or pastes a GS1 DataMatrix / EAN-13 with an Arabic keyboard (٦٢٢...) must get the
same parse and medicine match as the ASCII string a scanner sends. The plain barcode lookup already
normalizes digits (tests/test_medicines_barcode_digits.py); /api/clinical/parse-gs1 must too."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gs1_digits_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gs1digits.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.catalog.gs1 import parse_gs1_barcode  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ASCII_EAN = "9990001000017"
ARABIC_EAN = "٩٩٩٠٠٠١٠٠٠٠١٧"
PERSIAN_EAN = "۹۹۹۰۰۰۱۰۰۰۰۱۷"
# raw GS1 stream: (01) 09990001000017 (17) 261231 (10) B1 — the same medicine, as GS1 DataMatrix
ASCII_STREAM = "0109990001000017" + "17261231" + "10B1"
ARABIC_STREAM = "٠١٠٩٩٩٠٠٠١٠٠٠٠١٧" + "١٧٢٦١٢٣١" + "10B1"


class Gs1ArabicIndicDigitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(Medicine(
                name_en="GS1 Probe", name_ar="اختبار", brand_name="", active_ingredient="ing",
                barcode=ASCII_EAN, category="General", manufacturer="M", dosage_form="Tablet",
                strength="1", package_size="1", purchase_price=5, selling_price=8, min_stock=15,
                storage_requirements="", image_url="", requires_prescription=False,
                strips_per_box=1, tablets_per_strip=1, is_active=True,
            ))
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.barcode == ASCII_EAN).one().id
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_unit_plain_ean_in_arabic_indic_digits(self):
        parsed = parse_gs1_barcode(ARABIC_EAN)
        self.assertFalse(parsed["is_gs1"])
        self.assertEqual(parsed["ean13"], ASCII_EAN)
        self.assertEqual(parsed["raw"], ARABIC_EAN)  # raw echoes what was typed

    def test_unit_plain_ean_in_persian_digits(self):
        parsed = parse_gs1_barcode(PERSIAN_EAN)
        self.assertEqual(parsed["ean13"], ASCII_EAN)

    def test_unit_raw_stream_in_arabic_indic_digits(self):
        parsed = parse_gs1_barcode(ARABIC_STREAM)
        self.assertTrue(parsed["is_gs1"])
        self.assertEqual(parsed["gtin"], "09990001000017")
        self.assertEqual(parsed["ean13"], ASCII_EAN)
        self.assertEqual(parsed["expiry_date"], "2026-12-31")
        self.assertEqual(parsed["batch_number"], "B1")
        self.assertFalse(parsed["is_expired"])

    def test_unit_parenthesized_in_arabic_indic_digits(self):
        parsed = parse_gs1_barcode("(٠١)٠٩٩٩٠٠٠١٠٠٠٠١٧(١٧)٢٦١٢٣١(١٠)B1")
        self.assertTrue(parsed["is_gs1"])
        self.assertEqual(parsed["gtin"], "09990001000017")
        self.assertEqual(parsed["expiry_date"], "2026-12-31")

    def test_endpoint_matches_medicine_for_arabic_indic_ean(self):
        r = self.client.get("/api/clinical/parse-gs1", params={"code": ARABIC_EAN}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIsNotNone(body["medicine"], "typed Arabic-Indic EAN must match the stored ASCII barcode")
        self.assertEqual(body["medicine"]["id"], self.med_id)

    def test_endpoint_matches_medicine_for_arabic_indic_stream(self):
        r = self.client.get("/api/clinical/parse-gs1", params={"code": ARABIC_STREAM}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["is_gs1"])
        self.assertEqual(body["gtin"], "09990001000017")
        self.assertIsNotNone(body["medicine"])
        self.assertEqual(body["medicine"]["id"], self.med_id)

    def test_ascii_stream_still_parses_unchanged(self):
        r = self.client.get("/api/clinical/parse-gs1", params={"code": ASCII_STREAM}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["is_gs1"])
        self.assertEqual(body["gtin"], "09990001000017")
        self.assertEqual(body["medicine"]["id"], self.med_id)
