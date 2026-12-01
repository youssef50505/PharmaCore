"""Barcodes are visible ASCII: an invisible or non-ASCII character made a medicine unscannable and let a twin
with the real digits past the unique index."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_charset_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'charset.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _body(barcode, name="Charset"):
    return {"name_en": name, "name_ar": name, "barcode": barcode, "category": "General",
            "dosage_form": "Tablet", "purchase_price": 1, "selling_price": 2}


class BarcodeCharsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_create_rejects_invisible_and_non_ascii_characters(self):
        for bad in ("6221001999013\u200b", "62210 01999014", "６２２１００１９９９０１２"):
            r = self.client.post("/api/medicines", headers=self.auth, json=_body(bad))
            self.assertEqual(r.status_code, 422, (bad, r.text))

    def test_zero_width_twin_cannot_shadow_the_real_barcode(self):
        ok = self.client.post("/api/medicines", headers=self.auth, json=_body("6221001999020", "Real"))
        self.assertEqual(ok.status_code, 200, ok.text)
        twin = self.client.post("/api/medicines", headers=self.auth, json=_body("6221001999020\u200b", "Twin"))
        self.assertEqual(twin.status_code, 422, twin.text)

    def test_update_rejects_invisible_characters(self):
        m = self.client.post("/api/medicines", headers=self.auth, json=_body("6221001999030", "Upd")).json()
        r = self.client.put(f"/api/medicines/{m['id']}", headers={**self.auth, "If-Match": m["etag"]},
                            json={"barcode": "6221001999031\u200b"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_arabic_indic_digits_still_accepted_and_stored_as_ascii(self):
        r = self.client.post("/api/medicines", headers=self.auth, json=_body("٦٢٢١٠٠١٩٩٩٠٤٠", "Indic"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["barcode"], "6221001999040")


if __name__ == "__main__":
    unittest.main()
