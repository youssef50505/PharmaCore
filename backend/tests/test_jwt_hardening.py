"""JWT handling: invalid tokens give 401 (never 500), and changing a password ends old sessions.

Isolated temporary SQLite database, same pattern as the other backend tests.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_jwt_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'jwt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt as pyjwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.core.security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _forged(**payload_overrides):
    now = datetime.now(timezone.utc)
    payload = {"sub": "1", "role": "admin", "branch_id": 1, "iat": now, "exp": now + timedelta(hours=1)}
    payload.update(payload_overrides)
    return pyjwt.encode(payload, sec.SECRET_KEY, algorithm="HS256")


class JwtHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def auth(self, u, p):
        r = self.client.post("/api/auth/login", json={"username": u, "password": p})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_non_numeric_sub_is_401_not_500(self):
        r = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {_forged(sub='not-a-number')}"})
        self.assertEqual(r.status_code, 401, r.text)

    def test_missing_sub_is_401_not_500(self):
        token = _forged()
        payload = pyjwt.decode(token, sec.SECRET_KEY, algorithms=["HS256"])
        payload.pop("sub")
        r = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {pyjwt.encode(payload, sec.SECRET_KEY, algorithm='HS256')}"},
        )
        self.assertEqual(r.status_code, 401, r.text)

    def test_garbage_token_is_401(self):
        r = self.client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.token"})
        self.assertEqual(r.status_code, 401, r.text)

    def test_password_change_ends_old_sessions(self):
        headers = self.auth("pharmacist", "pharma123")
        # old token works before the change
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).status_code, 200)
        r = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "pharma123", "new_password": "pharma456new"},
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        # the token issued before the change must no longer work
        r = self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(r.status_code, 401, r.text)
        # signing in with the new password works
        self.auth("pharmacist", "pharma456new")
        # restore for other tests sharing this database
        headers = self.auth("pharmacist", "pharma456new")
        r = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "pharma456new", "new_password": "pharma123"},
            headers=headers,
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_admin_password_reset_ends_user_sessions(self):
        admin = self.auth("admin", "admin123")
        cashier = self.auth("cashier", "cash123")
        me = self.client.get("/api/auth/me", headers=cashier).json()
        r = self.client.put(f"/api/users/{me['id']}", json={"password": "cash999reset"}, headers=admin)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.get("/api/auth/me", headers=cashier)
        self.assertEqual(r.status_code, 401, r.text)
        # restore
        self.client.put(f"/api/users/{me['id']}", json={"password": "cash123"}, headers=admin)


if __name__ == "__main__":
    unittest.main()
