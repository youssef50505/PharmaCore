"""Contacts import: a mobile that lost its leading zero in Excel is stored as the number the pharmacy calls.

A pharmacist exports the old system's sheet, Excel stores «01012345678» as the number 1012345678, and the
importer saved it that way. The customer then cannot be found by typing the real number (phone identity is
the digits, and 1012345678 is not 01012345678) and every refill reminder goes to a number that does not exist.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ctimp_zero_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ctzero.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

HEADER = "name_en,name_ar,phone,email,address\n"


class ContactsImportMobileZeroTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def preview_only(self, rows: str) -> dict:
        r = self.c.post("/api/contacts/import/customers/preview",
                        files={"file": ("c.csv", (HEADER + rows).encode(), "text/csv")}, headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def run_import(self, rows: str) -> dict:
        data = (HEADER + rows).encode()
        r = self.c.post("/api/contacts/import/customers/preview",
                        files={"file": ("c.csv", data, "text/csv")}, headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        preview = r.json()
        a = self.c.post("/api/contacts/import/customers/apply",
                        files={"file": ("c.csv", data, "text/csv")},
                        data={"expected_sha256": preview["file_sha256"]}, headers=self.h["admin"])
        self.assertEqual(200, a.status_code, a.text)
        return preview

    def stored_phone(self, name_en: str) -> str:
        db = SessionLocal()
        try:
            row = db.query(Customer).filter(Customer.name_en == name_en).order_by(Customer.id.desc()).first()
            return row.phone if row else ""
        finally:
            db.close()

    def test_a_mobile_that_lost_its_zero_is_saved_with_the_zero(self):
        preview = self.run_import("Zero Test,اختبار الصفر,1012345678,,\n")
        self.assertEqual(self.stored_phone("Zero Test"), "01012345678")
        item = next(i for i in preview["items"] if i["name"] == "Zero Test")
        self.assertEqual(item["action"], "create")
        self.assertIn("01012345678", item["message_ar"])
        self.assertIn("ناقص الصفر", item["message_ar"])

    def test_a_number_that_already_has_its_zero_is_left_alone(self):
        preview = self.run_import("Zero Kept,اختبار سليم,01009876543,,\n")
        self.assertEqual(self.stored_phone("Zero Kept"), "01009876543")
        item = next(i for i in preview["items"] if i["name"] == "Zero Kept")
        self.assertEqual(item["message_ar"], "")

    def test_the_repaired_number_matches_the_customer_already_on_file(self):
        """The repair happens before the duplicate check, so the same line is not created twice."""
        db = SessionLocal()
        try:
            db.add(Customer(name_en="Already Stored", name_ar="مخزون", phone="01007771234", address="1 St"))
            db.commit()
        finally:
            db.close()
        preview = self.preview_only("Already Stored Again,مكرر,1007771234,,\n")
        item = next(i for i in preview["items"] if i["name"] == "Already Stored Again")
        self.assertEqual(item["action"], "existing")
        self.assertEqual(preview["counts"]["create"], 0)

    def test_a_supplier_landline_is_not_touched(self):
        data = ("name_en,name_ar,phone,email,address\n" "Supplier Test,مورد,1012345678,,\n").encode()
        r = self.c.post("/api/contacts/import/suppliers/preview",
                        files={"file": ("s.csv", data, "text/csv")}, headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        item = next(i for i in r.json()["items"] if i["name"] == "Supplier Test")
        self.assertEqual(item["message_ar"], "")


if __name__ == "__main__":
    unittest.main()
