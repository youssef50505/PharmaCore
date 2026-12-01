"""eda_catalog import: an Egyptian Drug Authority registry export (Arabic-first columns, no stock
columns) plans and applies exactly like a catalog import, is recorded under its own kind, and
lists registry-only columns as unrecognized instead of failing."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_edaimp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'edaimp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, CatalogImportRun, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "eda_registry_sample.csv"


class EdaCatalogImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls._reset_catalog()
        cls.c = TestClient(app, raise_server_exceptions=False)
        sec.clear_failed_logins("login:admin")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        cls.csv = FIXTURE.read_bytes()

    def setUp(self):
        # tests run alphabetically and apply before the previews: start each from an empty catalog
        self._reset_catalog()

    @staticmethod
    def _reset_catalog():
        """The seed brings demo medicines with stock and sales; these tests need a catalog that starts empty."""
        db = SessionLocal()
        try:
            for t in (t.name for t in reversed(Base.metadata.sorted_tables) if "medicine_id" in t.c):
                db.execute(__import__("sqlalchemy").text(f"DELETE FROM {t}"))
            db.query(Medicine).delete()
            db.query(CatalogImportRun).delete()
            db.query(AuditLog).filter(AuditLog.action.in_(("CATALOG_IMPORTED", "PRICE_LIST_APPLIED"))).delete()
            db.commit()
        finally:
            db.close()

    def post(self, step, **form):
        return self.c.post(f"/api/catalog/import/eda_catalog/{step}",
                           files={"file": ("eda.csv", self.csv, "text/csv")}, data=form, headers=self.h["admin"])

    def count(self, model):
        db = SessionLocal()
        try:
            return db.query(model).count()
        finally:
            db.close()

    def test_template_is_arabic_first_registry_layout(self):
        r = self.c.get("/api/catalog/import/template/eda-catalog", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbf"))
        text = r.content.decode("utf-8-sig").strip()
        self.assertIn("اسم المستحضر", text)
        self.assertIn("سعر الجمهور الجديد", text)

    def test_preview_maps_registry_columns_and_ignores_registry_only_ones(self):
        r = self.post("preview", generate_missing_barcodes="true")
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["kind"], "eda_catalog")
        self.assertEqual(j["counts"].get("create"), 2, j)
        self.assertEqual(j["counts"].get("error", 0), 0, j)
        # the registration-number column is not a catalog field: ignored, and said so
        self.assertIn("رقم التسجيل", j["columns_ignored"], j)
        # preview wrote nothing
        self.assertEqual((self.count(Medicine), self.count(CatalogImportRun)), (0, 0))
        # names landed in the right slots (Arabic registry name vs English trade name)
        labels = [i["label"] for i in j["items"] if i["action"] == "create"]
        self.assertTrue(any("Augmentin" in x for x in labels), labels)
        self.assertTrue(any("بروفين" in x for x in labels), labels)

    def test_apply_creates_and_records_kind(self):
        sha = self.post("preview", generate_missing_barcodes="true").json()["file_sha256"]
        r = self.post("apply", expected_sha256=sha, generate_missing_barcodes="true")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.count(Medicine), 2)
        db = SessionLocal()
        try:
            run = db.query(CatalogImportRun).one()
            self.assertEqual(run.kind, "eda_catalog")
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "CATALOG_IMPORTED").count(), 1)
            brufen = db.query(Medicine).filter(Medicine.name_ar == "بروفين ٤٠٠ مجم أقراص").one()
            self.assertTrue(brufen.barcode)  # generated: the registry carries no barcodes
            # Arabic-Indic digits in the price column parsed to a number
            self.assertEqual(sorted(m.official_price for m in db.query(Medicine).all()), [63.0, 120.0])
        finally:
            db.close()

    def test_preview_without_barcode_option_flags_rows_with_a_fix(self):
        # an EDA file has no barcode column at all: without the generate option every row is an
        # error whose message names the fix, so the user ticks "generate in-store barcodes".
        r = self.post("preview")
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["counts"].get("error"), 2, j)
        codes = {i["code"] for it in j["items"] for i in it["issues"] if i["level"] == "error"}
        self.assertEqual(codes, {"missing_barcode"}, j)


if __name__ == "__main__":
    unittest.main()
