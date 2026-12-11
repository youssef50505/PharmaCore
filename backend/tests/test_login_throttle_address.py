"""Address-wide login throttle: spraying a list of names from one client address is slowed.

The per-username keys never fire for a guesser who never repeats a name, and an attempt against a
name that does not exist still costs a full PBKDF2 hash (600k iterations), so one host could walk a
user list and keep the CPU busy. The `loginip:` key counts every failure from one address.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thrip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'thrip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402

# The shipped allowance (backend/app/core/login_throttle.py). Spelled out here on purpose: these
# tests must fail on their assertions against a build that has no address key, not on an import.
ADDRESS_FREE_TRIES = 100
ADDRESS_MAX_DELAY = 120

SPRAYER = "198.51.100.44"
OTHER = "203.0.113.90"


class LoginAddressThrottleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        for key in (f"loginip:{SPRAYER}", f"loginip:{OTHER}", "login:inventory", "loginall:inventory",
                    f"login:inventory|{OTHER}"):
            sec.clear_failed_logins(key)

    def _client(self, ip):
        return TestClient(app, client=(ip, 5000))

    def _login(self, client, username, password="wrong"):
        return client.post("/api/auth/login", json={"username": username, "password": password})

    def test_the_key_set_carries_one_address_wide_key(self):
        class _Req:
            class client:  # noqa: N801 - stands in for request.client
                host = SPRAYER

        keys = [key for key, _limits in sec.login_keys("someone", _Req())]
        self.assertIn(f"loginip:{SPRAYER}", keys)
        self.assertIn(f"login:someone|{SPRAYER}", keys)

    def test_walking_a_list_of_names_counts_against_the_address(self):
        client = self._client(SPRAYER)
        for name in ("nobody1", "nobody2", "nobody3", "nobody4", "nobody5"):
            self.assertEqual(self._login(client, name).status_code, 401)
        self.assertEqual(sec.failed_login_count(f"loginip:{SPRAYER}"), 5)

    def test_past_the_free_allowance_every_login_from_that_address_waits(self):
        client = self._client(SPRAYER)
        for _ in range(ADDRESS_FREE_TRIES):
            sec.record_failed_login(f"loginip:{SPRAYER}")
        r = self._login(client, "nobody6")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertIn("Retry-After", r.headers)
        self.assertLessEqual(int(r.headers["Retry-After"]), ADDRESS_MAX_DELAY)
        # a real password from the same address waits too: the address is what is being slowed
        self.assertEqual(self._login(client, "inventory", "inv123").status_code, 429)

    def test_a_success_clears_the_account_but_not_the_address(self):
        client = self._client(OTHER)
        for _ in range(3):
            self._login(client, "inventory", "wrong")
        self.assertEqual(self._login(client, "inventory", "inv123").status_code, 200)
        self.assertEqual(sec.failed_login_count(f"login:inventory|{OTHER}"), 0)
        self.assertEqual(sec.failed_login_count(f"loginip:{OTHER}"), 3)

    def test_another_address_is_unaffected(self):
        sprayer = self._client(SPRAYER)
        for _ in range(ADDRESS_FREE_TRIES):
            sec.record_failed_login(f"loginip:{SPRAYER}")
        self.assertEqual(self._login(sprayer, "nobody7").status_code, 429)
        self.assertEqual(self._login(self._client(OTHER), "inventory", "inv123").status_code, 200)


if __name__ == "__main__":
    unittest.main()
