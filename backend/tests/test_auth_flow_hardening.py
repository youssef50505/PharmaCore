"""Auth-flow hardening: unknown usernames must cost the same work as wrong passwords,
and every response carries baseline security headers."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_authflow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'authflow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.modules.auth import auth_service as core  # noqa: E402  (the login path lives here now)


class AuthFlowHardeningTests(unittest.TestCase):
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

    def test_unknown_username_still_verifies_against_the_dummy_hash(self):
        """Without this, an attacker can tell valid usernames apart by response time."""
        seen = []
        real = core.verify_password

        def spy(password, stored_hash):
            seen.append(stored_hash)
            return real(password, stored_hash)

        orig = core.verify_password
        core.verify_password = spy
        try:
            sec.clear_failed_logins("login:definitely_not_a_user")
            r = self.c.post("/api/auth/login", json={"username": "definitely_not_a_user", "password": "whatever12"})
        finally:
            core.verify_password = orig
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(seen, [sec.DUMMY_PASSWORD_HASH],
                         "unknown username must verify against DUMMY_PASSWORD_HASH to equalize timing")
        sec.clear_failed_logins("login:definitely_not_a_user")

    def test_wrong_password_for_known_user_uses_the_real_hash(self):
        seen = []
        real = core.verify_password

        def spy(password, stored_hash):
            seen.append(stored_hash)
            return real(password, stored_hash)

        orig = core.verify_password
        core.verify_password = spy
        try:
            sec.clear_failed_logins("login:inventory")
            r = self.c.post("/api/auth/login", json={"username": "inventory", "password": "wrong-pass"})
        finally:
            core.verify_password = orig
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], sec.DUMMY_PASSWORD_HASH)
        sec.clear_failed_logins("login:inventory")

    def test_baseline_security_headers_on_api_responses(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(r.headers.get("Referrer-Policy"), "same-origin")

    def test_security_headers_also_on_error_responses(self):
        r = self.c.get("/api/medicines")  # no token -> 401/403, headers must still be there
        self.assertIn(r.status_code, (401, 403), r.text)
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")


if __name__ == "__main__":
    unittest.main()
