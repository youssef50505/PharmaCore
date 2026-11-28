"""Login throttle is per username+IP (strict) plus a loose per-username guard across IPs.
A guesser on another IP must not lock the real owner out, and guessing must still be slowed."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thrpair_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'thr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class LoginThrottlePairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.attacker = TestClient(app, client=("198.51.100.7", 5000))
        cls.owner = TestClient(app, client=("203.0.113.20", 5000))

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        sec.clear_failed_logins("login:inventory")

    def _login(self, client, password):
        return client.post("/api/auth/login", json={"username": "inventory", "password": password})

    def test_attacker_on_other_ip_cannot_lock_owner_out(self):
        for _ in range(sec.LOGIN_FREE_TRIES + 3):
            self._login(self.attacker, "wrong")
        self.assertEqual(self._login(self.attacker, "wrong").status_code, 429)  # attacker is slowed
        r = self._login(self.owner, "inv123")
        self.assertEqual(r.status_code, 200, r.text)  # the owner is not

    def test_guessing_from_one_ip_is_throttled_even_with_right_password(self):
        for _ in range(sec.LOGIN_FREE_TRIES):
            self.assertEqual(self._login(self.attacker, "wrong").status_code, 401)
        r = self._login(self.attacker, "inv123")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertIn("Retry-After", r.headers)

    def test_guessing_spread_over_many_ips_is_still_slowed(self):
        for i in range(sec.LOGIN_USER_FREE_TRIES):
            c = TestClient(app, client=(f"192.0.2.{i + 1}", 5000))
            self.assertEqual(self._login(c, "wrong").status_code, 401)
        fresh = TestClient(app, client=("192.0.2.200", 5000))
        r = self._login(fresh, "wrong")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertLessEqual(int(r.headers["Retry-After"]), sec.LOGIN_USER_MAX_DELAY)

    def test_account_wide_wait_is_capped_at_one_minute(self):
        self.assertEqual(sec._delay_for(10_000, sec.LOGIN_USER_FREE_TRIES, sec.LOGIN_USER_BASE_DELAY, sec.LOGIN_USER_MAX_DELAY), 60)
        self.assertEqual(sec._delay_for(10_000), 300)

    def test_success_clears_this_ips_counter(self):
        for _ in range(3):
            self._login(self.owner, "wrong")
        self.assertEqual(self._login(self.owner, "inv123").status_code, 200)
        self.assertEqual(sec.failed_login_count("login:inventory|203.0.113.20"), 0)


if __name__ == "__main__":
    unittest.main()
