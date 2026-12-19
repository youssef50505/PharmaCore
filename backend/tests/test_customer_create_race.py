"""Two tills adding the same customer at the same moment leave one customer, not two (#2413).

The phone check is a warning, not a constraint: one family often gives the pharmacy one line, so `Customer.phone` is
deliberately not unique and the pharmacist may say "yes, add it anyway". That means the race has no IntegrityError to
catch - nothing in the schema can refuse the second row - and it has to be closed by making the check and the insert
one step.

Measured before the fix, on main `c280bf90`, with two concurrent requests: both returned 200, two rows were written
with the same phone_key, and the same request a second later was refused with 409. The refusal was real; the race
walked past it. A sequential test cannot see that, so this file fires both requests behind a barrier.
"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_customer_race_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'race.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# One number per test: the class shares a database, so a count in one test must not depend on another's rows.
RACE_PHONE = "01099998881"
SEQUENTIAL_PHONE = "01099998882"
SHARED_PHONE = "01099998883"


class CustomerCreateRaceTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self, phone):
        db = SessionLocal()
        try:
            return db.query(Customer).filter(Customer.phone == phone).all()
        finally:
            db.close()

    def create(self, name, phone, **extra):
        return self.c.post("/api/customers", headers=self.h,
                           json={"name_en": name, "phone": phone, "address": "12 Nile Street", **extra})

    def test_two_simultaneous_creates_leave_one_customer(self):
        self.assertEqual(self.rows(RACE_PHONE), [])
        barrier = threading.Barrier(2)
        codes = []

        def attempt(name):
            barrier.wait()
            codes.append(self.create(name, RACE_PHONE).status_code)

        threads = [threading.Thread(target=attempt, args=(f"RACE {i}",)) for i in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(sorted(codes), [200, 409],
                         f"one create has to win and one has to be refused, got {sorted(codes)}")
        self.assertEqual(len(self.rows(RACE_PHONE)), 1,
                         "the same number produced more than one customer: the check and the insert were interleaved")

    def test_the_sequential_refusal_still_says_the_same_thing(self):
        """The lock closes the race; it must not change what a plain second attempt is told."""
        self.assertEqual(self.create("FIRST", SEQUENTIAL_PHONE).status_code, 200)
        r = self.create("SECOND", SEQUENTIAL_PHONE)
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "customer_phone_shared")
        self.assertIn("already on file for", body["detail"])
        self.assertEqual(len(self.rows(SEQUENTIAL_PHONE)), 1)

    def test_a_shared_family_number_is_still_allowed_when_the_pharmacist_says_so(self):
        """A lock, not a constraint: the deliberate shared number has to keep working."""
        self.assertEqual(self.create("FATHER", SHARED_PHONE).status_code, 200)
        r = self.create("SON", SHARED_PHONE, allow_shared_phone=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.rows(SHARED_PHONE)), 2)


if __name__ == "__main__":
    unittest.main()
