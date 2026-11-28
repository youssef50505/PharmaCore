"""Logout kills only the token it was called with (jti denylist); other devices and old tokens keep working."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_logout_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'l.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import RevokedToken  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class LogoutRevocationTests(unittest.TestCase):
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

    def _login(self):
        sec.clear_failed_logins("login:cashier")
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["access_token"]

    def _me(self, tok):
        return self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code

    def test_tokens_carry_a_unique_jti(self):
        a, b = self._login(), self._login()
        ja = jwt.decode(a, sec.SECRET_KEY, algorithms=[sec.ALGORITHM])["jti"]
        jb = jwt.decode(b, sec.SECRET_KEY, algorithms=[sec.ALGORITHM])["jti"]
        self.assertTrue(ja and jb and ja != jb)

    def test_logout_kills_only_that_token(self):
        a, b = self._login(), self._login()
        self.assertEqual(self._me(a), 200)
        self.assertEqual(self._me(b), 200)
        r = self.c.post("/api/auth/logout", headers={"Authorization": f"Bearer {a}"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._me(a), 401, "logged-out token still works")
        self.assertEqual(self._me(b), 200, "other device was signed out too")

    def test_logout_twice_is_harmless(self):
        a = self._login()
        for _ in range(2):
            self.assertEqual(self.c.post("/api/auth/logout", headers={"Authorization": f"Bearer {a}"}).status_code, 200)

    def test_token_without_jti_still_works_until_it_expires(self):
        from datetime import datetime, timedelta, timezone
        db = SessionLocal()
        try:
            from app.models import User
            u = db.query(User).filter(User.username == "cashier").first()
            tok = jwt.encode({"sub": str(u.id), "tv": int(u.token_version or 0), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                             sec.SECRET_KEY, algorithm=sec.ALGORITHM)
        finally:
            db.close()
        self.assertEqual(self._me(tok), 200)

    def test_expired_denylist_rows_are_purged(self):
        db = SessionLocal()
        try:
            db.merge(RevokedToken(jti="old-one", expires_at=time.time() - 10))
            db.merge(RevokedToken(jti="live-one", expires_at=time.time() + 3600))
            db.commit()
        finally:
            db.close()
        self.assertGreaterEqual(sec.purge_expired_revocations(), 1)
        db = SessionLocal()
        try:
            self.assertIsNone(db.get(RevokedToken, "old-one"))
            self.assertIsNotNone(db.get(RevokedToken, "live-one"))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
