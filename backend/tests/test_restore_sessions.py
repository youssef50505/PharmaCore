"""A restore replaces the database, so every session opened before it must end."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rsess_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rsess.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class RestoreEndsSessionsTests(unittest.TestCase):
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

    def test_tokens_issued_before_a_restore_stop_working(self):
        admin = login(self.c, "admin", "admin123")
        cashier = login(self.c, "cashier", "cash123")
        self.assertEqual(self.c.get("/api/auth/me", headers=cashier).status_code, 200)
        name = self.c.post("/api/security/backup", headers=admin).json()["filename"]
        r = self.c.post(f"/api/security/restore/{name}", headers=admin, json={"confirm": name})
        self.assertEqual(r.status_code, 200, r.text)
        for who, h in (("cashier", cashier), ("admin", admin)):
            self.assertEqual(self.c.get("/api/auth/me", headers=h).status_code, 401,
                             f"{who}'s pre-restore token must be rejected after a restore")
        # a fresh login works and the restore is on the record
        fresh = login(self.c, "cashier", "cash123")
        self.assertEqual(self.c.get("/api/auth/me", headers=fresh).status_code, 200)
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "DATABASE_RESTORED").order_by(AuditLog.id.desc()).first()
            self.assertIsNotNone(row)
            self.assertIn("sessions", row.details.lower())
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
