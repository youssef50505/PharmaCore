"""A falling official price pulls the lots down through the guard (#2385, the last unguarded batch write).

The catalogue import capped any lot priced above a new, lower official price by assigning `batch.selling_price` directly,
under a `# noqa: selling_price` marker. It was the last marker in `app/`, and a marker is an unguarded write with a note
on it: nothing wrote the trace in the same place as every other batch price, and nothing would have noticed if the
assignment started moving the price the till charges.

It now goes through `price_change_guard.apply_to_batch` with `copy=True`: the lot's price is a copy of the medicine's
official price, which has already been through its own check in the same run, so it is recorded and not measured. That
distinction is the same one the guard makes for transit, branch transfer and a return to stock - a copied price is not a
price decision - and it is why an 80% official cut does not refuse the import over a lot nobody re-priced.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_import_cap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CatalogImportRun, Medicine, MedicineBatch, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

BARCODE = "6221001000014"  # the seed's Panadol Extra
HEAD = "barcode,name_en,official_price,selling_price\n"


class ImportBatchPriceCapTests(unittest.TestCase):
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
        for k in ("admin", "cashier", "pharmacist"):
            sec.clear_failed_logins(f"login:{k}")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers
    def post(self, step, body, who="admin", **form):
        return self.c.post(f"/api/catalog/import/catalog/{step}",
                           files={"file": ("f.csv", body.encode("utf-8-sig"), "text/csv")}, data=form, headers=self.h[who])

    def apply(self, body, who="admin", **form):
        sha = self.post("preview", body, who=who, **form).json()["file_sha256"]
        return self.post("apply", body, who=who, expected_sha256=sha, **form)

    def med(self):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == BARCODE).one()
            db.expunge(m)
            return m
        finally:
            db.close()

    def lots(self):
        """Every active lot of the seed medicine: the cap walks all of them, so the test counts what it found."""
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == BARCODE).one()
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == m.id,
                                                  MedicineBatch.status == "active").all()
            for b in rows:
                db.expunge(b)
            return rows
        finally:
            db.close()

    def price(self, value):
        """Put the medicine and its lot on a known shelf price.

        Written straight to the rows: the guard on the medicine form is not what this file tests, and going through it
        would make the fixture fail on the same limit the import is being measured against.
        """
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == BARCODE).one()
            m.official_price = value
            m.selling_price = value
            for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == m.id).all():
                b.selling_price = value
            db.commit()
        finally:
            db.close()

    def batch_history(self):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == BARCODE).one()
            return [h for h in db.query(MedicinePriceHistory)
                    .filter(MedicinePriceHistory.medicine_id == m.id,
                            MedicinePriceHistory.field == "batch_selling_price")
                    .order_by(MedicinePriceHistory.id.desc()).all()]
        finally:
            db.close()

    # -- the write that used to be marked
    def test_a_falling_official_price_caps_the_lots_through_the_guard(self):
        self.price(100)
        lots = len(self.lots())
        self.assertGreaterEqual(lots, 1, "the seed medicine has no active lot to cap")
        before = len(self.batch_history())
        r = self.apply(HEAD + f"{BARCODE},Panadol Extra,20,20\n", allow_large_price_changes=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["stats"]["batches_capped"], lots, r.text)
        self.assertEqual([b.selling_price for b in self.lots()], [20] * lots)
        rows = self.batch_history()
        self.assertEqual(len(rows), before + lots, "the cap left no trace")
        for row in rows[:lots]:
            self.assertEqual((row.old_value, row.new_value), (100, 20))
            self.assertEqual(row.rule, "capped")
            self.assertEqual(row.source, "import", "the cap has to be written by the one batch-price entry point")
            self.assertEqual(row.run_id, r.json()["run_id"])

    def test_the_cap_is_a_copy_and_is_not_measured(self):
        """An 80% official cut must not be refused because of a lot nobody re-priced."""
        self.price(100)
        r = self.apply(HEAD + f"{BARCODE},Panadol Extra,20,20\n", allow_large_price_changes=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.med().official_price, 20)

    def test_a_lot_below_the_new_official_price_is_left_alone(self):
        self.price(100)
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == BARCODE).one()
            for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == m.id).all():
                b.selling_price = 15  # already under the new official price of 20
            db.commit()
        finally:
            db.close()
        before = len(self.batch_history())
        r = self.apply(HEAD + f"{BARCODE},Panadol Extra,20,20\n", allow_large_price_changes=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["stats"]["batches_capped"], 0)
        self.assertEqual([b.selling_price for b in self.lots()], [15] * len(self.lots()),
                         "a lot under the new official price was moved for nothing")
        self.assertEqual(len(self.batch_history()), before)

    def test_the_import_still_holds_a_large_move_on_the_medicine_itself(self):
        """The copy exemption is for the lot's copied price, not for the medicine's own selling price."""
        self.price(100)
        body = HEAD + f"{BARCODE},Panadol Extra,20,20\n"
        preview = self.post("preview", body)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["counts"], {"held": 1}, "an 80% move on the medicine was not held")
        self.assertIn("large_price_change",
                      [i["code"] for it in preview.json()["items"] for i in it["issues"]])
        self.assertEqual(self.apply(body).status_code, 409)
        self.assertEqual(self.med().official_price, 100, "a refused import wrote something")
        self.assertEqual(self.med().selling_price, 100)


if __name__ == "__main__":
    unittest.main()
