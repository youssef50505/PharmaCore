"""Medicine edge cases: an explicit JSON null on an edit is refused (it used to be stored as NULL: min_stock broke the
whole medicines list with a 500, is_active hid the medicine, a null price silently became 0), and CSV import refuses
a stock level or text length the database cannot hold instead of a 500 (or a whole-file Postgres failure)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mededge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mededge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

NULLABLE_FIELDS = [
    "name_en", "name_ar", "brand_name", "active_ingredient", "barcode", "category", "manufacturer", "dosage_form",
    "strength", "package_size", "purchase_price", "selling_price", "min_stock", "storage_requirements", "image_url",
    "requires_prescription", "controlled_class", "strips_per_box", "tablets_per_strip", "is_active",
]
HDR = "barcode,name_en,name_ar,purchase_price,selling_price,min_stock\n"


class MedicineEdgeCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.mid = db.query(Medicine).first().id
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def imp(self, text):
        return self.c.post("/api/medicines/import/csv", headers=self.h, files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")})

    def test_explicit_null_refused_for_every_field_and_row_unchanged(self):
        before = self.c.get(f"/api/medicines/barcode/{self._barcode()}", headers=self.h).json()
        for field in NULLABLE_FIELDS:
            r = self.c.put(f"/api/medicines/{self.mid}", headers=self.h, json={field: None})
            self.assertEqual(r.status_code, 422, f"{field}: {r.status_code} {r.text[:120]}")
        after = self.c.get(f"/api/medicines/barcode/{self._barcode()}", headers=self.h).json()
        self.assertEqual(before, after)
        self.assertEqual(self.c.get("/api/medicines?limit=5", headers=self.h).status_code, 200)

    def _barcode(self):
        db = SessionLocal()
        try:
            return db.get(Medicine, self.mid).barcode
        finally:
            db.close()


    def test_invisible_only_names_refused_and_row_unchanged(self):
        """Zero-width and direction characters (ZWSP, BOM, LRM/RLM...) are stripped by the service, so a name
        made only of them must be refused up front, not saved as an empty string."""
        before = self.c.get(f"/api/medicines/barcode/{self._barcode()}", headers=self.h).json()
        for field in ("name_en", "name_ar"):
            r = self.c.put(f"/api/medicines/{self.mid}", headers=self.h, json={field: "\u200b\ufeff"})
            self.assertIn(r.status_code, (400, 422), f"{field}: {r.status_code} {r.text[:120]}")
        after = self.c.get(f"/api/medicines/barcode/{self._barcode()}", headers=self.h).json()
        self.assertEqual(before, after)
        r = self.c.post("/api/medicines", headers=self.h, json={
            "name_en": "\u200b", "name_ar": "\ufeff", "barcode": "EDGE-INV-1",
            "purchase_price": 1, "selling_price": 2,
        })
        self.assertIn(r.status_code, (400, 422), f"create: {r.status_code} {r.text[:120]}")

    def test_omitted_fields_still_update(self):
        r = self.c.put(f"/api/medicines/{self.mid}", headers=self.h, json={"min_stock": 7})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["min_stock"], 7)

    def test_csv_huge_min_stock_is_a_400_not_a_500(self):
        for value in ("99999999999999999999", "100000001"):
            r = self.imp(HDR + f"EDGE-1,A,س,1,2,{value}\n")
            self.assertEqual(r.status_code, 400, f"{value}: {r.status_code} {r.text[:120]}")
            self.assertEqual(r.json()["code"], "csv_numeric_invalid")
        self.assertEqual(self.imp(HDR + "EDGE-1,A,س,1,2,100000000\n").status_code, 200)

    def test_csv_over_long_barcode_or_name_refused_and_nothing_imported(self):
        r = self.imp(HDR + "EDGE-2,ok,س,1,2,5\n" + "E" + "9" * 100 + ",B,س,1,2,5\n")
        self.assertEqual(r.status_code, 400, r.text)
        r = self.imp(HDR + "EDGE-3," + "n" * 161 + ",س,1,2,5\n")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.c.get("/api/medicines?search=EDGE-2", headers=self.h).json(), [])


if __name__ == "__main__":
    unittest.main()
