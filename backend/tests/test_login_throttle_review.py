"""Throttle review: case-insensitive key, unknown names throttled like real ones, the other
password-checking endpoints are throttled, and stale rows are purged."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thrrev_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'thrrev.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LoginThrottle  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LoginThrottleReviewTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _login(self, user, pw):
        return self.c.post("/api/auth/login", json={"username": user, "password": pw})

    def test_username_case_does_not_reset_the_counter(self):
        sec.clear_failed_logins("login:pharmacist")
        for name in ["pharmacist", "Pharmacist", "PHARMACIST", "pharmacist", "Pharmacist"]:
            self.assertEqual(self._login(name, "bad-pass").status_code, 401)
        r = self._login("PhArMaCiSt", "pharma123")  # right password, still waiting
        self.assertEqual(r.status_code, 429, r.text)
        sec.clear_failed_logins("login:pharmacist")

    def test_unknown_username_is_throttled_like_a_real_one(self):
        codes = [self._login("ghost_user", "bad-pass").status_code for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])
        r = self._login("ghost_user", "bad-pass")
        self.assertIn("Retry-After", r.headers)
        self.assertGreaterEqual(int(r.headers["Retry-After"]), 1)

    def test_change_password_wrong_current_is_throttled(self):
        tok = self._login("inventory", "inv123").json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        body = {"current_password": "wrong-one", "new_password": "NewPass#12345"}
        codes = [self.c.post("/api/auth/change-password", json=body, headers=h).status_code for _ in range(6)]
        self.assertEqual(codes[:5], [400] * 5, codes)
        self.assertEqual(codes[5], 429, codes)

    def test_stale_rows_are_purged_fresh_rows_kept(self):
        now = time.time()
        db = SessionLocal()
        try:
            db.add(LoginThrottle(key="login:stale-one", failures=3, last_failure=now - sec.LOGIN_FORGET_AFTER - 10))
            db.add(LoginThrottle(key="login:fresh-one", failures=3, last_failure=now - 5))
            db.commit()
        finally:
            db.close()
        removed = sec.purge_stale_throttle_rows(now, force=True)
        self.assertGreaterEqual(removed, 1)
        db = SessionLocal()
        try:
            self.assertIsNone(db.get(LoginThrottle, "login:stale-one"))
            self.assertIsNotNone(db.get(LoginThrottle, "login:fresh-one"))
        finally:
            db.close()

    def test_purge_is_rate_limited(self):
        sec.purge_stale_throttle_rows(time.time(), force=True)
        self.assertEqual(sec.purge_stale_throttle_rows(time.time()), 0)


if __name__ == "__main__":
    unittest.main()
