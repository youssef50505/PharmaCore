"""A GTIN is one barcode however many leading zeros it carries: EAN-13 6221001999008 == GTIN-14 06221001999008.
Two medicines under both forms made a GS1 scan and a plain scan bill different products."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gtin_unique_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gtin.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _body(barcode, name="G"):
    return {"name_en": name, "name_ar": name, "barcode": barcode, "category": "General",
            "dosage_form": "Tablet", "purchase_price": 1, "selling_price": 2}


class GtinUniqueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def create(self, bc, name="G"):
        return self.c.post("/api/medicines", headers=self.h, json=_body(bc, name))

    def test_gtin14_then_ean13_of_the_same_product_is_refused(self):
        self.assertEqual(self.create("06221001999008", "A").status_code, 200)
        r = self.create("6221001999008", "B")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "medicine_barcode_taken")

    def test_ean13_then_gtin14_is_refused(self):
        self.assertEqual(self.create("6221001999015", "C").status_code, 200)
        r = self.create("06221001999015", "D")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "medicine_barcode_taken")

    def test_update_into_a_leading_zero_twin_is_refused(self):
        self.create("6221001999022", "E")
        f = self.create("6221001999039", "F").json()
        r = self.c.put(f"/api/medicines/{f['id']}", headers={**self.h, "If-Match": f["etag"]},
                       json={"barcode": "06221001999022"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "medicine_barcode_taken")

    def test_keeping_own_barcode_and_non_gtin_codes_are_unaffected(self):
        g = self.create("6221001999046", "G1").json()
        r = self.c.put(f"/api/medicines/{g['id']}", headers={**self.h, "If-Match": g["etag"]},
                       json={"barcode": "6221001999046", "min_stock": 20})
        self.assertEqual(r.status_code, 200, r.text)
        # other lengths and non-numeric codes keep the exact-string rule
        self.assertEqual(self.create("12345", "S1").status_code, 200)
        self.assertEqual(self.create("012345", "S2").status_code, 200)
        self.assertEqual(self.create("AB-1", "S3").status_code, 200)
        self.assertEqual(self.create("0AB-1", "S4").status_code, 200)

    def test_different_gtin_is_not_a_twin(self):
        self.assertEqual(self.create("6221001999053", "H").status_code, 200)
        self.assertEqual(self.create("06221001999060", "I").status_code, 200)


if __name__ == "__main__":
    unittest.main()
