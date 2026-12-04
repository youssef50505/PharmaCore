"""D52: the customers import accepted a phone the customer form refuses (letters, fewer than 4 digits).

Old docstring of the spelling test follows, kept for the shared setup.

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

    def preview(self, phone_in_file: str) -> dict:
        r = self.c.post("/api/contacts/import/customers/preview",
                        files={"file": ("c.csv", (HEADER + f"Shape Test,اختبار,{phone_in_file},,\n").encode(), "text/csv")},
                        headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_a_phone_with_letters_is_an_error_row(self):
        self.assertEqual("error", self.preview("call me")["items"][0]["action"])

    def test_a_phone_with_fewer_than_four_digits_is_an_error_row(self):
        self.assertEqual("error", self.preview("12")["items"][0]["action"])

    def test_a_normal_number_still_creates(self):
        self.assertEqual("create", self.preview("+20 100-123-4567")["items"][0]["action"])
        self.assertEqual("create", self.preview("٠١٠٠١٢٣٤٥٦٧")["items"][0]["action"])


if __name__ == "__main__":
    unittest.main()
