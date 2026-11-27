"""Deactivating a user ends their old tokens for good: reactivating must not bring an old token back."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_deact_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class DeactivateEndsSessionsTests(unittest.TestCase):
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
        sec.clear_failed_logins(f"login:{user}")
        r = self.c.post("/api/auth/login", json={"username": user, "password": pw})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_old_token_stays_dead_after_reactivation(self):
        admin = self._login("admin", "admin123")
        cashier = self._login("cashier", "cash123")
        self.assertEqual(self.c.get("/api/auth/me", headers=cashier).status_code, 200)
        db = SessionLocal()
        try:
            uid = db.query(User).filter(User.username == "cashier").first().id
        finally:
            db.close()
        r = self.c.put(f"/api/users/{uid}", headers=admin, json={"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.get("/api/auth/me", headers=cashier).status_code, 401)
        r = self.c.put(f"/api/users/{uid}", headers=admin, json={"is_active": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.get("/api/auth/me", headers=cashier).status_code, 401, "old token came back to life")
        self.assertEqual(self._login("cashier", "cash123") is not None, True)


if __name__ == "__main__":
    unittest.main()
