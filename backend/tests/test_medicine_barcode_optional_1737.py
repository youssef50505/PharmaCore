"""A medicine whose pack carries no barcode (#1737).

The new-medicine form used to fill the barcode with `6221001` plus a random number, so every medicine opened got a
number that was on no box. The duplicate guard then refused the save with `medicine_barcode_taken` for a number the
pharmacist never typed, and - worse - a save that went through stored a barcode the scanner would never find on the
shelf. The field is now optional: empty means "no barcode on the pack", and the service makes an in-store one and says
so in the record.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_1737_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'b.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class OptionalBarcodeTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def create(self, name, barcode=None):
        body = {"name_en": name, "name_ar": name, "purchase_price": 10, "selling_price": 15}
        if barcode is not None:
            body["barcode"] = barcode
        r = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_medicine_without_a_barcode_is_saved_with_an_in_store_one(self):
        created = self.create("NoBarcode1737")
        code = created.get("barcode", "")
        self.assertTrue(code, "the medicine was saved with no barcode at all")
        self.assertEqual(len(code), 13, code)
        # the 2x prefix is the range GS1 keeps for in-store codes, so it cannot collide with a manufacturer's GTIN
        self.assertTrue(code.startswith("2"), code)

    def test_the_in_store_code_passes_its_own_check_digit(self):
        from app.modules.catalog.importing.normalize import gs1_check_digit

        code = self.create("NoBarcodeCheck1737")["barcode"]
        self.assertEqual(gs1_check_digit(code[:-1]), int(code[-1]), code)

    def test_two_medicines_without_a_barcode_get_different_codes(self):
        first = self.create("NoBarcodeTwin1737", )["barcode"]
        second = self.create("NoBarcodeTwin1737")["barcode"]
        self.assertNotEqual(first, second, "two medicines cannot answer to one barcode")

    def test_the_record_says_the_barcode_was_generated(self):
        created = self.create("NoBarcodeAudit1737")
        db = SessionLocal()
        try:
            rows = (db.query(AuditLog)
                    .filter(AuditLog.entity_type == "medicine", AuditLog.entity_id == str(created["id"]))
                    .all())
        finally:
            db.close()
        text = " ".join((r.details or "") for r in rows)
        self.assertIn("in-store barcode", text, text)

    def test_a_barcode_the_pack_has_is_stored_as_typed(self):
        created = self.create("HasBarcode1737", "6221001999991")
        self.assertEqual(created["barcode"], "6221001999991")
        db = SessionLocal()
        try:
            rows = (db.query(AuditLog)
                    .filter(AuditLog.entity_type == "medicine", AuditLog.entity_id == str(created["id"]))
                    .all())
        finally:
            db.close()
        self.assertNotIn("in-store barcode", " ".join((r.details or "") for r in rows))
