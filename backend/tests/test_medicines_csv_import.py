"""Medicines CSV import: per-row errors instead of 500s, finite prices only, hard size cap, batched lookups."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_csvimp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'csvimp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

HD = "barcode,name_en,name_ar,purchase_price,selling_price\n"


class MedicinesCsvImportTests(unittest.TestCase):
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

    def imp(self, text, raw=None):
        data = raw if raw is not None else text.encode("utf-8-sig")
        return self.c.post("/api/medicines/import/csv", files={"file": ("m.csv", data, "text/csv")}, headers=self.h)

    def count(self, barcode):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.barcode == barcode).count()
        finally:
            db.close()

    def test_barcode_with_invisible_or_non_ascii_characters_is_rejected_and_imports_nothing(self):
        for bad in ("GOOD9\u200b", "BAD 9"):
            r = self.imp(HD + f"OKROW,A,ا,1,2\n{bad},B,ب,1,2\n")
            self.assertEqual(r.status_code, 400, (bad, r.text))
            self.assertEqual(r.json()["code"], "csv_numeric_invalid")
            self.assertIn("row 3", r.text)
        self.assertEqual(self.count("OKROW"), 0)

    def test_duplicate_barcode_in_file_is_a_clear_400_and_imports_nothing(self):
        r = self.imp(HD + "DUP1,A,ا,1,2\nOK1,B,ب,1,2\nDUP1,A2,ج,1,3\n")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("DUP1", r.text)
        self.assertIn("4", r.text)  # the second occurrence is on CSV row 4
        self.assertEqual(self.count("DUP1"), 0)
        self.assertEqual(self.count("OK1"), 0)

    def test_nan_and_inf_prices_rejected_with_row_number(self):
        for bad in ("nan", "inf", "-inf", "Infinity"):
            r = self.imp(HD + f"NF-{bad},A,ا,{bad},2\n")
            self.assertEqual(r.status_code, 400, (bad, r.text))
            self.assertIn("row 2", r.text)
            r = self.imp(HD + f"NF2-{bad},A,ا,1,{bad}\n")
            self.assertEqual(r.status_code, 400, (bad, r.text))

    def test_huge_price_rejected(self):
        r = self.imp(HD + "BIG1,A,ا,1,1e30\n")
        self.assertEqual(r.status_code, 400, r.text)

    def test_valid_import_creates_then_updates_with_arabic(self):
        r = self.imp(HD + "AR1,Panadol,باراسيتامول,5,8\nAR2,Brufen,بروفين,6,9\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"created": 2, "updated": 0, "reactivated": 0, "stock_batches": 0, "stock_units": 0, "stock_skipped_existing": 0})
        r = self.imp(HD + "AR1,Panadol 2,باراسيتامول جديد,5,10\n")
        self.assertEqual(r.json(), {"created": 0, "updated": 1, "reactivated": 0, "stock_batches": 0, "stock_units": 0, "stock_skipped_existing": 0})
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == "AR1").one()
            self.assertEqual((m.name_ar, m.selling_price), ("باراسيتامول جديد", 10.0))
        finally:
            db.close()

    def test_oversize_file_rejected_before_reading_it_all(self):
        big = (HD + "X1,A,ا,1,2\n").encode() + b"#" * (5 * 1024 * 1024 + 10)
        r = self.imp("", raw=big)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("5 MB", r.text)

    def test_lookups_are_batched_not_one_query_per_row(self):
        rows = "".join(f"BATCH{i},N{i},ن{i},1,2\n" for i in range(300))
        counter = {"n": 0}

        def count_q(conn, cursor, statement, *a):
            if "FROM medicines" in statement and statement.lstrip().upper().startswith("SELECT"):
                counter["n"] += 1

        event.listen(engine, "before_cursor_execute", count_q)
        try:
            r = self.imp(HD + rows)
        finally:
            event.remove(engine, "before_cursor_execute", count_q)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["created"], 300)
        self.assertLess(counter["n"], 20, counter)


if __name__ == "__main__":
    unittest.main()
