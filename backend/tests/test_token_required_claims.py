"""A token signed with our key but missing exp or sub must be rejected, and oversized current_password refused."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tokreq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class RequiredClaimsTests(unittest.TestCase):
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

    def _enc(self, payload):
        return jwt.encode(payload, sec.SECRET_KEY, algorithm=sec.ALGORITHM)

    def test_token_without_exp_is_rejected(self):
        tok = self._enc({"sub": "1"})
        with self.assertRaises(HTTPException) as cm:
            sec.decode_token(tok)
        self.assertEqual(cm.exception.status_code, 401)
        r = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 401)

    def test_token_without_sub_is_rejected(self):
        tok = self._enc({"exp": datetime.now(timezone.utc) + timedelta(hours=1)})
        with self.assertRaises(HTTPException) as cm:
            sec.decode_token(tok)
        self.assertEqual(cm.exception.status_code, 401)

    def test_normal_token_still_decodes(self):
        tok = self._enc({"sub": "1", "exp": datetime.now(timezone.utc) + timedelta(hours=1)})
        self.assertEqual(sec.decode_token(tok)["sub"], "1")

    def test_huge_current_password_is_refused_before_hashing(self):
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = self.c.post("/api/auth/change-password", headers=h, json={"current_password": "x" * 5000, "new_password": "Another-Pass-1"})
        self.assertEqual(r.status_code, 422, r.text)


if __name__ == "__main__":
    unittest.main()
