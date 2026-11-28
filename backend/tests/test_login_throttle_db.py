"""Login throttle state lives in the DB, so it is shared across processes and survives restarts."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'thr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LoginThrottle  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class LoginThrottleDbTests(unittest.TestCase):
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

    def _login(self, password):
        return self.c.post("/api/auth/login", json={"username": "inventory", "password": password})

    def test_failures_are_stored_in_db_and_shared(self):
        key = "login:inventory|testclient"
        sec.clear_failed_logins(key)
        for _ in range(3):
            self.assertEqual(self._login("nope").status_code, 401)
        # state must be in the DB table, readable from a brand-new session (i.e. another process)
        db = SessionLocal()
        try:
            row = db.query(LoginThrottle).filter(LoginThrottle.key == key).first()
            self.assertIsNotNone(row, "throttle state was not persisted to the DB")
            self.assertEqual(row.failures, 3)
        finally:
            db.close()
        # two more failures put the account into the waiting state
        for _ in range(2):
            self.assertEqual(self._login("nope").status_code, 401)
        r = self._login("inv123")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertIn("Retry-After", r.headers)
        # clearing removes the DB row and the correct password works again
        sec.clear_failed_logins(key)
        db = SessionLocal()
        try:
            self.assertIsNone(db.query(LoginThrottle).filter(LoginThrottle.key == key).first())
        finally:
            db.close()
        self.assertEqual(self._login("inv123").status_code, 200)

    def test_stale_state_is_forgotten(self):
        key = "login:cashier|testclient"
        sec.clear_failed_logins(key)
        for _ in range(5):
            self.assertEqual(
                self.c.post("/api/auth/login", json={"username": "cashier", "password": "nope"}).status_code, 401)
        self.assertEqual(
            self.c.post("/api/auth/login", json={"username": "cashier", "password": "nope"}).status_code, 429)
        # last failure older than LOGIN_FORGET_AFTER -> record dropped, no 429
        db = SessionLocal()
        try:
            row = db.query(LoginThrottle).filter(LoginThrottle.key == key).first()
            row.last_failure = row.last_failure - sec.LOGIN_FORGET_AFTER - 5
            db.commit()
        finally:
            db.close()
        self.assertEqual(
            self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
