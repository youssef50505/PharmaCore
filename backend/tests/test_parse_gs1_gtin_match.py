"""parse-gs1 matches a medicine by its GTIN-14 column, not only by barcode.

The catalog import stores a canonical zero-padded GTIN-14 in Medicine.gtin. A scanned GS1
DataMatrix whose GTIN is not the barcode's leading-zero form used to match nothing; the
endpoint must answer to the GTIN the pack carries."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gs1_gtin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gs1gtin.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# The pack's GTIN-14 and the medicine's EAN-13 barcode are deliberately different products codes:
# only the gtin column can match this scan.
GTIN14 = "09990001000017"
EAN13_FROM_GTIN = "9990001000017"
STORED_BARCODE = "5550001000012"
STREAM = "01" + GTIN14 + "17" + "261231" + "10" + "B1"


class ParseGs1GtinMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(Medicine(
                name_en="Gtin Only", name_ar="جيتين", brand_name="", active_ingredient="ing",
                barcode=STORED_BARCODE, gtin=GTIN14, category="General", manufacturer="M",
                dosage_form="Tablet", strength="1", package_size="1", purchase_price=5,
                selling_price=8, min_stock=15, storage_requirements="", image_url="",
                requires_prescription=False, strips_per_box=1, tablets_per_strip=1, is_active=True,
            ))
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.gtin == GTIN14).one().id
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_gtin_matches_when_barcode_does_not(self):
        r = self.client.get("/api/clinical/parse-gs1", params={"code": STREAM}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["gtin"], GTIN14)
        self.assertEqual(body["ean13"], EAN13_FROM_GTIN)
        self.assertIsNotNone(body["medicine"], "the GTIN-14 column must match a scanned pack")
        self.assertEqual(body["medicine"]["id"], self.med_id)
        self.assertEqual(body["medicine"]["barcode"], STORED_BARCODE)

    def test_parenthesized_gtin_matches(self):
        r = self.client.get(
            "/api/clinical/parse-gs1",
            params={"code": f"(01){GTIN14}(17)261231(10)B1"},
            headers=self.auth,
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIsNotNone(body["medicine"])
        self.assertEqual(body["medicine"]["id"], self.med_id)

    def test_barcode_match_still_wins(self):
        # A scan of the stored EAN-13 barcode still matches through the barcode column.
        r = self.client.get("/api/clinical/parse-gs1", params={"code": STORED_BARCODE}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIsNotNone(body["medicine"])
        self.assertEqual(body["medicine"]["id"], self.med_id)
