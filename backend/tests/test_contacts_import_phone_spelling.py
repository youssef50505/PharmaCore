"""Contacts import: a customer whose phone is already on file in another spelling must not be created twice.

The importer's own contract says a customer with the same phone is reported as "existing" and left
untouched. It compared the cleaned number from the file against the stored value verbatim, so a stored
"0100 123 4567" (the POS phone field allows spaces) or "+201012345678" never matched "01001234567", and
the import created a second customer with the same number. Their debt and purchase history then split
across two records.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ctimp_phone_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ctphone.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

HEADER = "name_en,name_ar,phone,email,address\n"


class ContactsImportPhoneSpellingTests(unittest.TestCase):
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

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Customer).filter(Customer.phone.in_(("0100 123 4567", "+201000000001"))).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    def preview(self, phone_in_file: str) -> dict:
        r = self.c.post("/api/contacts/import/customers/preview",
                        files={"file": ("c.csv", (HEADER + f"Spelling Test,اختبار,{phone_in_file},,\n").encode(), "text/csv")},
                        headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def add_customer(self, phone: str) -> None:
        db = SessionLocal()
        try:
            db.add(Customer(name_en="Stored Spelling", name_ar="مخزون", phone=phone, address="1 St"))
            db.commit()
        finally:
            db.close()

    def test_a_stored_phone_with_spaces_matches_the_same_number_without_them(self):
        self.add_customer("0100 123 4567")
        report = self.preview("01001234567")
        self.assertEqual("existing", report["items"][0]["action"], report["items"][0])

    def test_a_stored_phone_with_the_country_prefix_matches_the_local_form(self):
        self.add_customer("+201000000001")
        report = self.preview("01000000001")
        self.assertEqual("existing", report["items"][0]["action"], report["items"][0])

    def test_a_genuinely_new_number_is_still_created(self):
        report = self.preview("01099999999")
        self.assertEqual("create", report["items"][0]["action"], report["items"][0])


if __name__ == "__main__":
    unittest.main()
