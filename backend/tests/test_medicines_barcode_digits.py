"""Barcode digit handling: Arabic-Indic digits must never strand a medicine.

A pharmacist types or pastes a barcode with an Arabic keyboard (٦٢٢...). Scanners always
send ASCII. Lookup must find the medicine either way, and create/update/import must store
ASCII so a scanner can always find what was saved."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'barcode.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BarcodeDigitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(Medicine(
                name_en="Scan Me", name_ar="امسحني", brand_name="", active_ingredient="ing",
                barcode="6221001999001", category="General", manufacturer="M", dosage_form="Tablet",
                strength="1", package_size="1", purchase_price=5, selling_price=8, min_stock=15,
                storage_requirements="", image_url="", requires_prescription=False,
                strips_per_box=1, tablets_per_strip=1, is_active=True,
            ))
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_lookup_with_arabic_indic_digits_finds_ascii_barcode(self):
        r = self.client.get("/api/medicines/barcode/٦٢٢١٠٠١٩٩٩٠٠١", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["barcode"], "6221001999001")

    def test_create_with_arabic_indic_barcode_stores_ascii(self):
        r = self.client.post("/api/medicines", headers=self.auth, json={
            "name_en": "Typed Arabic", "name_ar": "مكتوب", "barcode": "٦٢٢١٠٠١٩٩٩٠٠٢",
            "category": "General", "dosage_form": "Tablet", "purchase_price": 1, "selling_price": 2,
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["barcode"], "6221001999002")
        # a scanner sends the ASCII digits
        r2 = self.client.get("/api/medicines/barcode/6221001999002", headers=self.auth)
        self.assertEqual(r2.status_code, 200)

    def test_update_with_arabic_indic_barcode_stores_ascii(self):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine).filter(Medicine.barcode == "6221001999002").one().id
        finally:
            db.close()
        r = self.client.put(f"/api/medicines/{med_id}", headers=self.auth, json={"barcode": "٦٢٢١٠٠١٩٩٩٠٠٣"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["barcode"], "6221001999003")

    def test_csv_import_with_arabic_indic_barcode_matches_ascii_row(self):
        r = self.client.post(
            "/api/medicines/import/csv", headers=self.auth,
            files={"file": ("meds.csv", "barcode,name_en,name_ar,purchase_price,selling_price\n٦٢٢١٠٠١٩٩٩٠٠١,Scan Me Renamed,امسحني,5,9\n", "text/csv")},
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body.get("created"), 0)
        self.assertEqual(body.get("updated"), 1)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Medicine).filter(Medicine.barcode == "6221001999001").one().name_en, "Scan Me Renamed")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
