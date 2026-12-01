"""Medicines API contract: a null in an update is refused (it used to break the whole list), history of a missing
medicine is a 404, CSV import keeps prices it was not given and round-trips names, errors speak Arabic."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medcontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medcontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class MedicinesApiContract(unittest.TestCase):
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
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def imp(self, text: str):
        return self.c.post("/api/medicines/import/csv", headers=self.h, files={"file": ("m.csv", text.encode("utf-8"))})

    def test_null_in_update_is_refused_and_list_still_works(self):
        for field in ("min_stock", "is_active", "category", "selling_price", "strips_per_box", "name_en"):
            r = self.c.put(f"/api/medicines/{self.mid}", headers=self.h, json={field: None})
            self.assertEqual(r.status_code, 422, field)
        self.assertEqual(self.c.get("/api/medicines", headers=self.h).status_code, 200)

    def test_history_of_missing_medicine_is_404(self):
        self.assertEqual(self.c.get("/api/medicines/999999/history", headers=self.h).status_code, 404)
        self.assertEqual(self.c.get(f"/api/medicines/{self.mid}/history", headers=self.h).status_code, 200)

    def test_import_without_price_columns_keeps_prices(self):
        self.assertEqual(self.imp("barcode,name_en,purchase_price,selling_price\nKP1,Keep,12.5,20\n").status_code, 200)
        r = self.imp("barcode,name_en\nKP1,Keep renamed\n")
        self.assertEqual(r.json()["updated"], 1, r.text)
        med = self.c.get("/api/medicines/barcode/KP1", headers=self.h).json()
        self.assertEqual((med["name_en"], med["purchase_price"], med["selling_price"]), ("Keep renamed", 12.5, 20))

    def test_import_needs_the_header_row(self):
        for body in ("", "foo,bar\n1,2\n", "barcode;name_en\nX;Y\n"):
            r = self.imp(body)
            self.assertEqual(r.status_code, 400, body)
            self.assertEqual(r.json()["code"], "csv_columns_missing")

    def test_export_then_import_keeps_names_that_start_with_a_sign(self):
        self.assertEqual(self.imp("barcode,name_en,purchase_price,selling_price\nRT1,-Dash name,1,2\n").status_code, 200)
        exported = self.c.get("/api/medicines/export/csv", headers=self.h).content
        r = self.c.post("/api/medicines/import/csv", headers=self.h, files={"file": ("m.csv", exported)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.get("/api/medicines/barcode/RT1", headers=self.h).json()["name_en"], "-Dash name")

    def test_medicine_errors_are_arabic_for_arabic_screens(self):
        ar = {**self.h, "Accept-Language": "ar"}
        r = self.c.get("/api/medicines/barcode/does-not-exist", headers=ar)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "medicine_barcode_not_found")
        self.assertIn("الباركود", r.json()["detail"])
        r = self.c.get("/api/medicines/barcode/does-not-exist", headers={**self.h, "Accept-Language": "en"})
        self.assertEqual(r.json()["detail"], "No medicine found matching this barcode.")


if __name__ == "__main__":
    unittest.main()
