"""Barcode scan lookup must not resurrect a deactivated medicine.

The studio dropdown and the medicines list hide inactive medicines, and the parse-gs1
endpoint matches only active rows; the barcode lookup route answered 200 for a deactivated
barcode, so a scan in the Barcode & QR Studio surfaced a medicine the page itself refuses
to list (and its "Send to POS" handoff then matched nothing)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_active_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'barcode_active.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _med(barcode: str, name: str, active: bool) -> Medicine:
    return Medicine(
        name_en=name, name_ar=name, brand_name="", active_ingredient="ing",
        barcode=barcode, category="General", manufacturer="M", dosage_form="Tablet",
        strength="1", package_size="1", purchase_price=5, selling_price=8, min_stock=15,
        storage_requirements="", image_url="", requires_prescription=False,
        strips_per_box=1, tablets_per_strip=1, is_active=active,
    )


class BarcodeLookupActiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(_med("6221001777006", "Active Med", True))
            db.add(_med("6221001777005", "Retired Med", False))
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_active_medicine_is_found(self):
        r = self.client.get("/api/medicines/barcode/6221001777006", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["barcode"], "6221001777006")

    def test_deactivated_medicine_is_not_found(self):
        r = self.client.get("/api/medicines/barcode/6221001777005", headers=self.auth)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "medicine_barcode_not_found")

    def test_unknown_barcode_is_still_not_found(self):
        r = self.client.get("/api/medicines/barcode/0000000000000", headers=self.auth)
        self.assertEqual(r.status_code, 404)


if __name__ == "__main__":
    unittest.main()
