"""An import is the rows, not the bytes (#2356).

Measured on main `c280bf90`: file A applied -> 200, units 10. The same rows saved with CRLF line endings have another
sha256, were treated as a new file, and applied again -> 200, units 20. The same bytes again was refused
(`duplicate_file`), so the guard was working on the wrong identity: the export, not the data.

This file pins both sides of that: the same data in another formatting is the same import and is refused with its own
code, while a real edit - a changed quantity - is still a new import. `overwrite` proceeds past the guard: the owner
saying "do it again" is an intent, not a mistake to be blocked.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_import_identity_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'identity.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CatalogImportRun, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

HEADER = "barcode,name_en,official_price,quantity,expiry_date,batch_number"
ROW = "6220000000017,Panadol,36.50,10,2027-12-31,B1"
BODY = f"{HEADER}\n{ROW}\n"


def gtin13(n: int) -> str:
    body = "622" + str(n).zfill(9)
    return body + str((10 - sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body))) % 10) % 10)


class ImportIdentityTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.core.guards import export_guard
        export_guard.reset()
        self.empty_catalog()
        db = SessionLocal()
        try:
            db.query(CatalogImportRun).delete()
            db.commit()
        finally:
            db.close()

    @staticmethod
    def empty_catalog():
        tables = [t.name for t in Base.metadata.sorted_tables if "medicine_id" in t.c]
        raw = engine.raw_connection()
        try:
            raw.execute("PRAGMA foreign_keys=OFF")
            for name in tables:
                raw.execute(f'DELETE FROM "{name}"')
            raw.execute("DELETE FROM medicines")
            raw.commit()
            raw.execute("PRAGMA foreign_keys=ON")
        finally:
            raw.close()

    # -- helpers
    def post(self, step, data, **form):
        if isinstance(data, str):
            data = data.encode("utf-8-sig")
        return self.c.post(f"/api/catalog/import/catalog/{step}",
                           files={"file": ("f.csv", data, "text/csv")}, data=form, headers=self.h["admin"])

    def preview(self, data):
        r = self.post("preview", data)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def apply(self, data, **form):
        sha = self.preview(data)["file_sha256"]
        return self.post("apply", data, expected_sha256=sha, **form)

    def units(self):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).all())
        finally:
            db.close()

    def runs(self):
        db = SessionLocal()
        try:
            return db.query(CatalogImportRun).all()
        finally:
            db.close()

    # -- the case that was measured wrong
    def test_the_same_rows_with_other_line_endings_are_the_same_import(self):
        first = self.apply(BODY)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.units(), 10)

        crlf = BODY.replace("\n", "\r\n")
        self.assertNotEqual(self.preview(crlf)["file_sha256"], self.preview(BODY)["file_sha256"],
                            "the two files have to differ in bytes, or this test proves nothing")

        second = self.apply(crlf, add_stock_to_existing=True)
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["detail"]["code"], "duplicate_rows")
        self.assertEqual(self.units(), 10, "the same rows were applied twice and doubled the stock")

    def test_the_same_bytes_keep_the_old_code_and_message(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        again = self.apply(BODY, add_stock_to_existing=True)
        self.assertEqual(again.status_code, 409, again.text)
        detail = again.json()["detail"]
        self.assertEqual(detail["code"], "duplicate_file")
        self.assertIn("This exact file was already applied in run #", detail["message"])
        self.assertIn("نفس الملف ده اتنفّذ قبل كده", detail["message"])

    def test_the_two_refusals_are_distinguishable(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        same_bytes = self.apply(BODY, add_stock_to_existing=True).json()["detail"]
        same_rows = self.apply(BODY.replace("\n", "\r\n"), add_stock_to_existing=True).json()["detail"]
        self.assertNotEqual(same_bytes["code"], same_rows["code"])
        self.assertNotEqual(same_bytes["message"], same_rows["message"])
        self.assertIn("نفس الصفوف دي", same_rows["message"])

    # -- an explicit intent proceeds
    def test_overwrite_proceeds_past_the_guard(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        again = self.apply(BODY.replace("\n", "\r\n"), overwrite=True, add_stock_to_existing=True)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(self.units(), 20, "overwrite asked for the rows to be applied again, so the stock doubles")

    def test_overwrite_proceeds_on_the_same_bytes_too(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        again = self.apply(BODY, overwrite=True, add_stock_to_existing=True)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(self.units(), 20)

    # -- formatting is normalised, a value is not
    def test_a_changed_quantity_is_a_new_import(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        changed = BODY.replace(",10,", ",11,")
        r = self.apply(changed, add_stock_to_existing=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.units(), 21)

    def test_a_changed_price_is_a_new_import(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        changed = BODY.replace("36.50", "38.00")
        r = self.apply(changed, add_stock_to_existing=True)
        self.assertEqual(r.status_code, 200, r.text)

    def test_decimal_formatting_is_the_same_number(self):
        """36.5 and 36.50 are one price typed two ways; the row set has not changed."""
        self.assertEqual(self.apply(BODY.replace("36.50", "36.5")).status_code, 200)
        r = self.apply(BODY.replace("36.50", "36.50"), add_stock_to_existing=True)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["code"], "duplicate_rows")

    def test_trailing_whitespace_and_row_order_are_the_same_import(self):
        two = f"{HEADER}\n{gtin13(1)},Panadol,36.50,10,2027-12-31,B1\n{gtin13(2)},Augmentin,50,5,2027-12-31,B2\n"
        self.assertEqual(self.apply(two).status_code, 200)
        shuffled = (f"{HEADER}\n{gtin13(2)},Augmentin,50,5,2027-12-31,B2  \n"
                    f"{gtin13(1)} , Panadol,36.50,10,2027-12-31,B1\n")
        r = self.apply(shuffled, add_stock_to_existing=True)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["code"], "duplicate_rows")

    def test_the_run_records_both_identities(self):
        self.assertEqual(self.apply(BODY).status_code, 200)
        run = self.runs()[0]
        self.assertEqual(len(run.file_sha256), 64)
        self.assertEqual(len(run.rows_fingerprint), 64)
        self.assertNotEqual(run.file_sha256, run.rows_fingerprint)


if __name__ == "__main__":
    unittest.main()
