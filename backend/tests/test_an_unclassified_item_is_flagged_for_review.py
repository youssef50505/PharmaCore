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

import sqlalchemy as sa  # noqa: E402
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


class TheDefaultItselfTests(unittest.TestCase):
    """The column default, and the rows that were already there when it moved.

    The API defaulting to exempt was not enough. Imports, scripts and every money drill write Medicine rows below the
    API, and a `shop` column default taxes all of them the moment the shop records its rate.
    """

    def test_a_row_written_below_the_api_is_exempt(self):
        with SessionLocal() as db:
            med = Medicine(name_en="ROW-01", name_ar="صنف", barcode="ROW-01",
                           purchase_price=10, selling_price=20, min_stock=0)
            db.add(med)
            db.commit()
            mid = med.id
        with SessionLocal() as db:
            med = db.get(Medicine, mid)
            self.assertEqual(med.tax_treatment, "exempt",
                             "a catalogue row nobody classified is exempt, so the shop's rate never reaches it")
            self.assertEqual(med.tax_reason_code, "vat_exempt_medicine")

    def test_the_desktop_path_writes_exempt_with_no_treatment_named(self):
        """The desktop runs SQLite built by `create_all` from the model: an item created there, naming nothing,
        has to come out exempt, with the medicine reason, and flagged. This is the path a pharmacy actually uses."""
        from app.core.database import Base as _Base, engine as _engine

        _Base.metadata.create_all(bind=_engine)
        with _engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO medicines (name_en, name_ar, barcode, purchase_price, selling_price, min_stock, "
                "strips_per_box, tablets_per_strip) "
                "VALUES ('DESK-01', 'صنف', 'DESK-01', 10, 20, 0, 1, 1)"))
        with _engine.connect() as conn:
            row = conn.execute(sa.text(
                "SELECT tax_treatment, tax_reason_code, tax_review_needed FROM medicines "
                "WHERE barcode = 'DESK-01'")).fetchone()
        self.assertEqual(row[0], "exempt", "a raw insert below the ORM lands on the model's server default")
        self.assertEqual(row[1], "vat_exempt_medicine")
        self.assertTrue(bool(row[2]), "and nobody chose it, so it is flagged")

    def test_an_orm_create_that_names_no_treatment_is_flagged(self):
        with SessionLocal() as db:
            med = Medicine(name_en="FLAG-01", name_ar="صنف", barcode="FLAG-01",
                           purchase_price=10, selling_price=20, min_stock=0)
            db.add(med)
            db.commit()
            mid = med.id
        with SessionLocal() as db:
            med = db.get(Medicine, mid)
            self.assertEqual(med.tax_treatment, "exempt")
            self.assertEqual(med.tax_reason_code, "vat_exempt_medicine")
            self.assertTrue(med.tax_review_needed, "a default nobody chose is exactly what the flag is for")

    def test_the_migration_moves_every_row_from_before_the_change(self):
        import importlib.util

        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        scratch = Path(tempfile.mkdtemp(prefix="pharmacore_0088_")) / "old.db"
        engine_old = sa.create_engine(f"sqlite:///{scratch.as_posix()}")
        with engine_old.begin() as conn:
            conn.execute(sa.text(
                "CREATE TABLE medicines (id INTEGER PRIMARY KEY, "
                "tax_treatment VARCHAR(8) NOT NULL DEFAULT 'shop', "
                "tax_reason_code VARCHAR(32) NOT NULL DEFAULT 'shop_default', "
                "tax_review_needed BOOLEAN NOT NULL DEFAULT 0)"))
            for i in (1, 2):
                conn.execute(sa.text(
                    "INSERT INTO medicines (id, tax_treatment, tax_reason_code, tax_review_needed) "
                    "VALUES (:i, 'shop', 'shop_default', 0)"), {"i": i})
        path = Path(__file__).resolve().parent.parent / "migrations/versions/0088_medicine_tax_review_flag.py"
        spec = importlib.util.spec_from_file_location("migration_0088", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with engine_old.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        with engine_old.connect() as conn:
            rows = conn.execute(sa.text(
                "SELECT id, tax_treatment, tax_reason_code, tax_review_needed FROM medicines ORDER BY id")).fetchall()
        engine_old.dispose()
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row[1], "exempt", "a catalogue row from before the change is exempt")
            self.assertEqual(row[2], "vat_exempt_medicine")
            self.assertEqual(bool(row[3]), True, "and the owner is told nobody chose it")


if __name__ == "__main__":
    unittest.main()
