"""Old 120k-iteration hashes keep working and are upgraded to the current scheme on login."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rehash_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rehash.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


def legacy_hash(password):
    salt = "ab" * 16
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


class RehashTests(unittest.TestCase):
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

    def test_new_hashes_use_current_scheme(self):
        h = sec.hash_password("secret123")
        self.assertTrue(h.startswith("pbkdf2_sha256_600k$"))
        self.assertTrue(sec.verify_password("secret123", h))
        self.assertFalse(sec.verify_password("nope", h))
        self.assertFalse(sec.needs_rehash(h))

    def test_legacy_hash_still_verifies(self):
        h = legacy_hash("old-pass1")
        self.assertTrue(sec.verify_password("old-pass1", h))
        self.assertFalse(sec.verify_password("wrong", h))
        self.assertTrue(sec.needs_rehash(h))

    def test_login_with_legacy_hash_works_and_upgrades(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.password_hash = legacy_hash("cash123")
            db.commit()
        finally:
            db.close()
        sec.clear_failed_logins("login:cashier")
        bad = self.c.post("/api/auth/login", json={"username": "cashier", "password": "bad"})
        self.assertEqual(bad.status_code, 401)
        db = SessionLocal()
        try:
            self.assertTrue(db.query(User).filter(User.username == "cashier").first().password_hash.startswith("pbkdf2_sha256$"),
                            "a failed login must not change the hash")
        finally:
            db.close()
        sec.clear_failed_logins("login:cashier")
        ok = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(ok.status_code, 200, ok.text)
        db = SessionLocal()
        try:
            h = db.query(User).filter(User.username == "cashier").first().password_hash
        finally:
            db.close()
        self.assertTrue(h.startswith("pbkdf2_sha256_600k$"))
        again = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(again.status_code, 200, again.text)


if __name__ == "__main__":
    unittest.main()
