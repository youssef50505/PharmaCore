"""A retired medicine scanned at the till says it is retired (#1493).

The barcode lookup filtered `Medicine.is_active == True` and answered 404 `medicine_barcode_not_found` for a medicine
the shop had deactivated - the same answer as a code the catalogue never had. The cashier's next move with "not found"
is to type the barcode again or go looking for the box, on a medicine the shop deliberately stopped stocking, and the
move after that is a duplicate card for something that already exists.

So the row is looked up without the active filter and named: 400 `medicine_inactive`, with the medicine in the message.
An unknown code keeps its 404, unchanged.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_inactive_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'inactive.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

EAN13 = "6221001000014"
GTIN14 = "0" + EAN13
UNKNOWN = "9990007777777"


class InactiveBarcodeLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.barcode == EAN13).first()
            assert med is not None, "seed no longer provides the Panadol Extra barcode this suite relies on"
            cls.name_en, cls.name_ar = med.name_en, med.name_ar
        finally:
            db.close()
        cls.c = TestClient(app)
        for k in ("admin", "pharmacist", "cashier"):
            sec.clear_failed_logins(f"login:{k}")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                      "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.activate()

    def tearDown(self):
        self.activate()

    def activate(self):
        db = SessionLocal()
        try:
            db.query(Medicine).filter(Medicine.barcode == EAN13).update({"is_active": True})
            db.commit()
        finally:
            db.close()

    def deactivate_through_the_api(self):
        med_id = self.scan(EAN13, "admin").json()["id"]
        r = self.c.delete(f"/api/medicines/{med_id}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

    def scan(self, code, who="admin"):
        return self.c.get(f"/api/medicines/barcode/{code}", headers=self.h[who])

    # -- the case that was wrong
    def test_a_retired_medicine_is_named_not_called_missing(self):
        self.deactivate_through_the_api()
        r = self.scan(EAN13)
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body["code"], "medicine_inactive")
        self.assertIn(self.name_en, body["detail"], "the cashier has to see which medicine it is")
        self.assertNotIn("No medicine found matching this barcode", body["detail"])

    def test_the_message_is_written_for_the_cashier_in_both_languages(self):
        self.deactivate_through_the_api()
        detail = self.scan(EAN13).json()["detail"]
        self.assertIn("ask the pharmacist", detail)
        self.assertIn("اسأل الصيدلي", detail)
        self.assertIn(self.name_en, detail)

    def test_the_cashier_gets_the_same_answer(self):
        self.deactivate_through_the_api()
        r = self.scan(EAN13, "cashier")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "medicine_inactive"), r.text)

    def test_the_carton_gtin_of_a_retired_medicine_is_also_retired(self):
        self.deactivate_through_the_api()
        r = self.scan(GTIN14)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "medicine_inactive"), r.text)

    # -- everything else stays as it was
    def test_an_unknown_code_is_still_not_found(self):
        r = self.scan(UNKNOWN)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "medicine_barcode_not_found")

    def test_an_active_medicine_still_returns_the_medicine(self):
        r = self.scan(EAN13)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["barcode"], EAN13)

    def test_reactivating_makes_it_scannable_again(self):
        self.deactivate_through_the_api()
        self.assertEqual(self.scan(EAN13).status_code, 400)
        self.activate()
        self.assertEqual(self.scan(EAN13).status_code, 200)


if __name__ == "__main__":
    unittest.main()
