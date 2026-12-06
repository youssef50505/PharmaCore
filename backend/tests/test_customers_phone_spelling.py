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
from app.models import Customer  # noqa: E402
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
        # a warning naming who already has the number, not a refusal: the pharmacist decides
        self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), r.text)
        self.assertIn("Same Person", r.json()["detail"])
        # and the same number may still be a second customer (a family shares a line) when they say so
        ok = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": "The Same Person Again", "phone": "+20 01055550101", "address": "Cairo",
                               "allow_shared_phone": True})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_TC_CUST_PHONE_04_adding_the_same_line_with_0020_is_refused(self):
        self.assertEqual(self.mk("01055550102").status_code, 200)
        r = self.mk("0020 010 5555 0102", "Same Line")
        self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), r.text)

    def test_TC_CUST_PHONE_05_changing_a_phone_onto_a_line_already_on_file_is_refused(self):
        self.assertEqual(self.mk("01055550103").status_code, 200)
        other = self.mk("01055550104").json()
        r = self.c.put(f"/api/customers/{other['id']}", headers=self.h, json={"phone": "+20 01055550103"})
        self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), r.text)

    def test_TC_CUST_PHONE_06_searching_the_plus_20_zero_spelling_finds_the_customer_on_file(self):
        created = self.mk("01055550105").json()
        self.assertIn(created["id"], self.ids_for("+20 01055550105"))

    def test_TC_CUST_PHONE_07_searching_the_local_spelling_finds_a_customer_saved_with_plus_20_zero(self):
        created = self.mk("+20 01055550106").json()
        self.assertIn(created["id"], self.ids_for("01055550106"))

    def test_TC_CUST_PHONE_08_a_father_and_his_son_may_share_one_number(self):
        father = self.mk("01055550777", "Father").json()
        son = self.c.post("/api/customers", headers=self.h,
                          json={"name_en": "Son", "phone": "01055550777", "address": "Cairo", "allow_shared_phone": True})
        self.assertEqual(son.status_code, 200, son.text)
        listed = self.ids_for("01055550777")
        self.assertIn(father["id"], listed)
        self.assertIn(son.json()["id"], listed)

    def test_TC_CUST_PHONE_09_a_real_different_line_is_still_a_different_customer(self):
        self.assertEqual(self.mk("01055550107").status_code, 200)
        self.assertEqual(self.mk("01055550108").status_code, 200)


class PhoneSpellingVolumeTests(unittest.TestCase):
    """A working pharmacy, not a demo: 500 customers on file, twenty of them typed the way people type
    (+20 and the trunk zero), half of those saved in that form and half saved locally. The list has to find
    each of the twenty by either spelling, and neither spelling may create a second card for them."""

    LEGACY = 20

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            rows = []
            for i in range(500):
                number = f"010{1000000 + i:08d}"
                if i < cls.LEGACY // 2:
                    phone = f"+20 {number}"          # saved the way a form takes it: +20 then the mobile with its zero
                elif i < cls.LEGACY:
                    phone = number                   # the same line saved the local way
                else:
                    phone = f"011{2000000 + i:08d}"
                rows.append(Customer(name_en=f"Volume {i}", name_ar="", phone=phone, address="Cairo"))
            db.add_all(rows)
            db.commit()
            cls.legacy = [(r.id, r.phone) for r in db.query(Customer).filter(Customer.id.isnot(None)).order_by(Customer.id).limit(cls.LEGACY).all()]
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @staticmethod
    def spellings(stored):
        """The two shapes the same line is written in: local 0100... and international +20 0100..."""
        digits = stored.replace("+20 ", "").replace(" ", "")
        local = digits if digits.startswith("0") else "0" + digits
        return local, "+20 " + local

    def search(self, term):
        r = self.c.get("/api/customers", headers=self.h, params={"search": term, "limit": 50})
        self.assertEqual(r.status_code, 200, r.text)
        return [row["id"] for row in r.json()]

    def test_TC_CUST_PHONE_20_all_twenty_old_form_customers_are_found_in_both_spellings(self):
        self.assertEqual(len(self.legacy), self.LEGACY)
        for cid, stored in self.legacy:
            for spelling in self.spellings(stored):
                self.assertEqual(self.search(spelling), [cid], f"{spelling} (saved as {stored})")

    def test_TC_CUST_PHONE_21_none_of_the_twenty_can_be_added_again_in_the_other_spelling(self):
        for _cid, stored in self.legacy:
            local, international = self.spellings(stored)
            other = international if stored == local else local
            r = self.c.post("/api/customers", headers=self.h,
                            json={"name_en": "Duplicate", "phone": other, "address": "Cairo"})
            self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), f"{other} vs {stored}")

    def test_TC_CUST_PHONE_22_a_customer_cannot_be_moved_onto_one_of_the_twenty(self):
        other = self.c.post("/api/customers", headers=self.h,
                            json={"name_en": "Mover", "phone": "01277770000", "address": "Cairo"}).json()
        _cid, stored = self.legacy[0]
        local, international = self.spellings(stored)
        move_to = international if stored == local else local
        r = self.c.put(f"/api/customers/{other['id']}", headers=self.h, json={"phone": move_to})
        self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), r.text)


if __name__ == "__main__":
    unittest.main()
