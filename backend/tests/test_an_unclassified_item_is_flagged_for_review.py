"""An item created without anyone choosing its VAT treatment is exempt, and says so out loud (#2165).

Egypt exempts medicines, so `exempt` is the right default for a pharmacy catalogue and the item sells on the first
ring. But a default nobody chose is a guess, and a guess that never surfaces is how a shop ends up charging the
wrong VAT for a year. So a create that carries no treatment flags the item, the settings screen counts the flagged
ones, and classifying an item clears its flag. A caller that does send a treatment is not flagged: it chose.

Isolated temporary SQLite.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_taxreview_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'review.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class UnclassifiedItemIsFlaggedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def create(self, barcode, **extra):
        r = self.c.post("/api/medicines", headers=self.h, json={
            "name_en": f"ITEM-{barcode}", "name_ar": f"صنف {barcode}", "barcode": barcode,
            "purchase_price": 10, "selling_price": 20, "min_stock": 0, **extra})
        self.assertEqual(r.status_code in (200, 201), True, r.text)
        return r.json()

    def flagged_ids(self):
        r = self.c.get("/api/settings/tax-review", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {row["id"] for row in r.json()["items"]}, r.json()["count"]

    def test_a_create_that_chooses_nothing_is_exempt_and_flagged(self):
        body = self.create("REV-01")
        mid = body.get("id", body.get("medicine", {}).get("id"))
        with SessionLocal() as db:
            med = db.get(Medicine, mid)
            self.assertEqual(med.tax_treatment, "exempt", "the default is still exempt, so the item sells today")
            self.assertTrue(med.tax_review_needed, "and the shop is told nobody chose it")
        ids, count = self.flagged_ids()
        self.assertIn(mid, ids, "the settings counter is where the default stops being invisible")
        self.assertGreaterEqual(count, 1)

    def test_a_create_that_chooses_its_treatment_is_not_flagged(self):
        body = self.create("REV-02", tax_treatment="shop", tax_reason_code="shop_default")
        mid = body.get("id", body.get("medicine", {}).get("id"))
        with SessionLocal() as db:
            med = db.get(Medicine, mid)
            self.assertEqual(med.tax_treatment, "shop")
            self.assertFalse(med.tax_review_needed, "a caller that said what it wanted is not asked again")
        ids, _count = self.flagged_ids()
        self.assertNotIn(mid, ids)

    def test_classifying_a_flagged_item_clears_its_flag(self):
        body = self.create("REV-03")
        mid = body.get("id", body.get("medicine", {}).get("id"))
        ids, _count = self.flagged_ids()
        self.assertIn(mid, ids, "flagged before anyone looks at it")
        r = self.c.patch(f"/api/catalog/vat-treatment/{mid}", headers=self.h,
                         json={"treatment": "exempt", "reason_code": "vat_exempt_medicine"})
        self.assertEqual(r.status_code, 200, r.text)
        ids, _count = self.flagged_ids()
        self.assertNotIn(mid, ids, "the flag asked for a look, and it got one")

    def test_a_reason_that_does_not_belong_to_the_treatment_is_refused_by_name(self):
        r = self.c.post("/api/medicines", headers=self.h, json={
            "name_en": "ITEM-REV-04", "name_ar": "صنف", "barcode": "REV-04",
            "purchase_price": 10, "selling_price": 20, "min_stock": 0,
            "tax_treatment": "exempt", "tax_reason_code": "shop_default"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "tax_reason_code_invalid", r.text)
        # the message has to name the allowed reasons, or the caller is left guessing what the closed set is
        self.assertIn("vat_exempt_medicine", r.text)


if __name__ == "__main__":
    unittest.main()
