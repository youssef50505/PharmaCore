"""The quick import names the columns it did not read (#2349).

Measured before the fix on a clean database: a file whose only price column was `official_price` answered 200 with
`updated: 1`, no price moved, and the answer said nothing about the column it skipped. A silent skip reads as success,
so the owner closes the screen believing the prices were loaded.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ignored_cols_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ignored.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CsvImportIgnoredColumnsTests(unittest.TestCase):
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
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def imp(self, text):
        return self.c.post("/api/medicines/import/csv", files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")},
                           headers=self.h)

    def price(self, barcode):
        db = SessionLocal()
        try:
            row = db.query(Medicine).filter(Medicine.barcode == barcode).first()
            return None if row is None else float(row.selling_price)
        finally:
            db.close()

    def test_a_price_column_nobody_reads_is_named_in_the_answer(self):
        r = self.imp("barcode,name_en,name_ar,purchase_price,official_price\nIGN1,Ignored One,دواء,60,320\n")
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertEqual(1, body["updated"] + body["created"], body)
        self.assertIn("columns_ignored", body, "the answer must name the columns it skipped, not skip them in silence")
        self.assertEqual(["official_price"], body["columns_ignored"], body)
        # and the price did not move, which is exactly why the owner has to be told
        self.assertEqual(0.0, self.price("IGN1"))

    def test_a_second_spelling_of_a_column_it_reads_is_not_called_ignored(self):
        r = self.imp("barcode,name_en,name_ar,cost,selling price\nIGN2,Ignored Two,دواء,60,120\n")
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual([], r.json()["columns_ignored"], r.json())
        self.assertEqual(120.0, self.price("IGN2"))

    def test_a_file_with_only_the_columns_it_reads_reports_an_empty_list(self):
        r = self.imp("barcode,name_en,name_ar,purchase_price,selling_price,min_stock\nIGN3,Ignored Three,دواء,60,90,5\n")
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual([], r.json()["columns_ignored"], r.json())


if __name__ == "__main__":
    unittest.main()
