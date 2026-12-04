"""A customer is found by their phone number whatever way it is typed or stored.

The number reaches the pharmacy in many shapes: from a call log (01005551234), from WhatsApp
(+20 100 555 1234), from a paper file (0100 555 1234), or typed on an Arabic keyboard
(٠١٠٠٥٥٥١٢٣٤). They are all the same line, so the search box must find the same customer, and the
POS customer picker (same endpoint) must find them too.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custphone_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custphone.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerPhoneSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # four customers, the same kind of number stored in the four shapes it arrives in
        cls.people = [
            ("Spaced Number", "مسافة", "0100 555 1234", "الجيزة"),
            ("Plus Number", "دولي", "+20 100 666 2345", "القاهرة"),
            ("Plain Number", "عادي", "01007771234", "الإسكندرية"),
            ("Arabic Digits", "عربي", "٠١٠٠٨٨٨١٢٣٤", "المنصورة"),
        ]
        for en, ar, phone, addr in cls.people:
            r = cls.c.post("/api/customers", headers=cls.h, json={"name_en": en, "name_ar": ar, "phone": phone, "address": addr})
            assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def find(self, term):
        r = self.c.get("/api/customers", headers=self.h, params={"search": term})
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json() if isinstance(r.json(), list) else r.json()["items"]
        return {x["name_en"] for x in rows}

    def test_a_number_saved_with_spaces_is_found_without_them(self):
        self.assertIn("Spaced Number", self.find("01005551234"))

    def test_a_number_saved_without_spaces_is_found_with_them(self):
        self.assertIn("Spaced Number", self.find("0100 555 1234"))

    def test_the_international_form_finds_the_local_form(self):
        self.assertIn("Spaced Number", self.find("+20 100 555 1234"))
        self.assertIn("Plus Number", self.find("01006662345"))
        self.assertIn("Plus Number", self.find("201006662345"))

    def test_the_number_without_the_leading_zero_is_found(self):
        self.assertIn("Spaced Number", self.find("1005551234"))

    def test_arabic_indic_digits_are_found_from_an_ascii_keyboard_and_the_other_way(self):
        self.assertIn("Arabic Digits", self.find("01008881234"))
        self.assertIn("Plain Number", self.find("٠١٠٠٧٧٧١٢٣٤"))

    def test_a_long_fragment_finds_the_customer(self):
        self.assertIn("Spaced Number", self.find("5551234"))

    def test_the_number_does_not_bring_back_someone_else(self):
        found = self.find("01005551234")
        self.assertEqual(found, {"Spaced Number"})

    def test_name_address_and_code_search_still_work(self):
        self.assertIn("Plain Number", self.find("عادي"))
        self.assertIn("Arabic Digits", self.find("المنصورة"))
        self.assertIn("Plus Number", self.find("دولي"))


if __name__ == "__main__":
    unittest.main()
