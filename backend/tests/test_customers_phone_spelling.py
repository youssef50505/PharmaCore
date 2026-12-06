"""The same phone number typed the way people actually type it is one customer.

An Egyptian writes the mobile as 0100 555 0101, and on a form often as +20 0100 555 0101 (the country
code and the trunk zero together) or 0020 0100 555 0101. Every one of those is the same line. If the
system treats the +20 0... spelling as a new number, the pharmacy ends up with the same customer twice:
the duplicate carries its own debt, its own history and its own loyalty points, and neither card shows
the whole person. The same gap made a search for that spelling miss the customer already on file, which
is how the duplicate gets created in the first place.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custphone_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'phone.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.customers.customers_service import phone_key  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.search import phone_like_patterns  # noqa: E402


class PhoneSpellingTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, phone, name="Same Person"):
        return self.c.post("/api/customers", headers=self.h, json={"name_en": name, "phone": phone, "address": "Cairo"})

    def ids_for(self, term):
        r = self.c.get("/api/customers", headers=self.h, params={"search": term})
        self.assertEqual(r.status_code, 200, r.text)
        return [row["id"] for row in r.json()]

    # --- the number itself -------------------------------------------------------------------------

    def test_TC_CUST_PHONE_01_every_spelling_of_one_line_has_one_key(self):
        local = phone_key("01055550101")
        for spelling in ("+20 01055550101", "002001055550101", "+201055550101", "0105 555 0101", "٠١٠٥٥٥٥٠١٠١"):
            self.assertEqual(phone_key(spelling), local, spelling)

    def test_TC_CUST_PHONE_02_search_patterns_cover_the_country_code_with_the_trunk_zero(self):
        patterns = phone_like_patterns("+20 01055550101")
        self.assertIn("%01055550101%", patterns, patterns)

    # --- what the pharmacist sees ------------------------------------------------------------------

    def test_TC_CUST_PHONE_03_adding_the_same_line_with_plus_20_and_zero_is_refused(self):
        self.assertEqual(self.mk("01055550101").status_code, 200)
        r = self.mk("+20 01055550101", "The Same Person Again")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_phone_taken"), r.text)

    def test_TC_CUST_PHONE_04_adding_the_same_line_with_0020_is_refused(self):
        self.assertEqual(self.mk("01055550102").status_code, 200)
        r = self.mk("0020 010 5555 0102", "Same Line")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_phone_taken"), r.text)

    def test_TC_CUST_PHONE_05_changing_a_phone_onto_a_line_already_on_file_is_refused(self):
        self.assertEqual(self.mk("01055550103").status_code, 200)
        other = self.mk("01055550104").json()
        r = self.c.put(f"/api/customers/{other['id']}", headers=self.h, json={"phone": "+20 01055550103"})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_phone_taken"), r.text)

    def test_TC_CUST_PHONE_06_searching_the_plus_20_zero_spelling_finds_the_customer_on_file(self):
        created = self.mk("01055550105").json()
        self.assertIn(created["id"], self.ids_for("+20 01055550105"))

    def test_TC_CUST_PHONE_07_searching_the_local_spelling_finds_a_customer_saved_with_plus_20_zero(self):
        created = self.mk("+20 01055550106").json()
        self.assertIn(created["id"], self.ids_for("01055550106"))

    def test_TC_CUST_PHONE_08_a_real_different_line_is_still_a_different_customer(self):
        self.assertEqual(self.mk("01055550107").status_code, 200)
        self.assertEqual(self.mk("01055550108").status_code, 200)


if __name__ == "__main__":
    unittest.main()
