"""The add-medicine form never invents a barcode that looks like a printed GTIN (#1737).

It used to pre-fill 6221001 plus six random digits: 622 is Egypt's GS1 member prefix, so the invented code was shaped
exactly like a real Egyptian GTIN with no check digit - a recall lookup by barcode could match a product whose box does
not exist. Now the field starts empty, a pack with no barcode is an explicit choice, and the server generates one from
the importer's own EAN-13 prefix-2 generator so the two can never be confused.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_kind_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bk.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.catalog.importing.normalize import gs1_check_digit, internal_barcode  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def payload(**over):
    base = {"name_en": "Test Box", "name_ar": "علبة اختبار", "barcode": "", "barcode_kind": "printed",
            "purchase_price": 10, "selling_price": 15, "initial_quantity": 0}
    base.update(over)
    return base


class BarcodeKindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")

    def test_a_printed_barcode_is_still_required_when_the_pack_has_one(self):
        r = self.c.post("/api/medicines", json=payload(), headers=self.h)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("medicine_barcode_required", r.text)

    def test_an_in_store_barcode_is_generated_and_carries_its_check_digit(self):
        r = self.c.post("/api/medicines", json=payload(barcode_kind="in_store"), headers=self.h)
        self.assertIn(r.status_code, (200, 201), r.text)
        body = r.json()
        code = body["barcode"]
        self.assertEqual(body["barcode_kind"], "in_store")
        self.assertTrue(code.startswith("2"), "an in-store code uses the GS1 restricted-circulation prefix")
        self.assertEqual(len(code), 13)
        self.assertEqual(gs1_check_digit(code[:-1]), int(code[-1]), "a generated code carries its check digit")

    def test_a_second_in_store_medicine_gets_a_different_code(self):
        first = self.c.post("/api/medicines", json=payload(name_en="Box A", name_ar="أ", barcode_kind="in_store"),
                            headers=self.h).json()
        second = self.c.post("/api/medicines", json=payload(name_en="Box B", name_ar="ب", barcode_kind="in_store"),
                             headers=self.h).json()
        self.assertNotEqual(first["barcode"], second["barcode"])

    def test_a_typed_barcode_is_kept_and_stays_printed(self):
        r = self.c.post("/api/medicines", json=payload(barcode="1234567890128"), headers=self.h)
        self.assertIn(r.status_code, (200, 201), r.text)
        self.assertEqual(r.json()["barcode_kind"], "printed")
        self.assertEqual(r.json()["barcode"], "1234567890128")

    def test_the_generator_is_deterministic_per_product(self):
        self.assertEqual(internal_barcode("seed", 0), internal_barcode("seed", 0))
        self.assertNotEqual(internal_barcode("seed", 0), internal_barcode("seed", 1))

    def test_the_review_lists_barcodes_that_fail_the_check_digit(self):
        # a code shaped like an Egyptian GTIN with a wrong last digit: exactly what the old form produced
        self.c.post("/api/medicines", json=payload(name_en="Bad Code", name_ar="سيئ", barcode="6221001123456"),
                    headers=self.h)
        r = self.c.get("/api/medicines/barcode-review", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertGreaterEqual(body["count"], 1)
        self.assertIn("6221001123456", [m["barcode"] for m in body["medicines"]])


if __name__ == "__main__":
    unittest.main()
