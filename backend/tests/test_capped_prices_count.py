"""The import answer counts the shelf prices the official-price rule brought down.

The rule is named row by row (`items[].price.selling_rule == "capped"`), but a file of two hundred rows says nothing
at the top: without a count the answer reads as a clean run unless every row is read. One counter, and the detail
stays in the rows.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_capped_count_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'capped.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

CSV = "barcode,official_price\nCAP-1,90\nCAP-2,90\n"


class CappedPricesCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # CAP-1 sells ABOVE its official price (120 over 100), so the new official 90 caps it to 90.
            db.add(Medicine(name_en="Capped One", name_ar="دواء", barcode="CAP-1", purchase_price=60.0,
                            selling_price=120.0, official_price=100.0, min_stock=0))
            # CAP-2 sells BELOW the official price: the pharmacy's own discount is left alone.
            db.add(Medicine(name_en="Capped Two", name_ar="دواء", barcode="CAP-2", purchase_price=60.0,
                            selling_price=70.0, official_price=100.0, min_stock=0))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, step, sha=None):
        data = {"overwrite": "true"}
        if sha:
            data["expected_sha256"] = sha
        return self.c.post(f"/api/catalog/import/price_list/{step}",
                           files={"file": ("prices.csv", CSV.encode("utf-8-sig"), "text/csv")},
                           data=data, headers=self.h)

    def price(self, barcode):
        db = SessionLocal()
        try:
            return float(db.query(Medicine).filter(Medicine.barcode == barcode).one().selling_price)
        finally:
            db.close()

    def test_the_answer_counts_the_prices_the_official_rule_capped(self):
        preview = self.call("preview")
        self.assertEqual(200, preview.status_code, preview.text)
        self.assertEqual(1, preview.json()["stats"]["selling_prices_capped"], preview.json()["stats"])
        applied = self.call("apply", preview.json()["file_sha256"])
        self.assertEqual(200, applied.status_code, applied.text)
        self.assertEqual(1, applied.json()["stats"]["selling_prices_capped"], applied.json()["stats"])
        self.assertEqual(90.0, self.price("CAP-1"), "the capped price must actually be the new official price")
        self.assertEqual(70.0, self.price("CAP-2"), "a price below the official one is a discount, not a cap")


if __name__ == "__main__":
    unittest.main()
