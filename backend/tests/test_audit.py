"""Audit trail: price edits are logged with old and new value, filters work, admin only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_aud_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'aud.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.seed import seed_database  # noqa: E402


class AuditTests(unittest.TestCase):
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
        cls.h = {}
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[k] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_price_change_logged_and_filters(self):
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            mid, old = med.id, med.selling_price
        finally:
            db.close()
        r = self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 7}, headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)
        logs = self.c.get("/api/security/audit-logs?group=prices", headers=self.h["admin"]).json()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["username"], "pharmacist")
        self.assertIn(f"{old} -> {old + 7}", logs[0]["details"])
        self.assertEqual(logs[0]["severity"], "warning")
        # same value again: no new price log
        self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 7}, headers=self.h["pharmacist"])
        self.assertEqual(len(self.c.get("/api/security/audit-logs?group=prices", headers=self.h["admin"]).json()), 1)
        self.assertGreaterEqual(len(self.c.get("/api/security/audit-logs?username=pharmacist", headers=self.h["admin"]).json()), 1)
        self.assertEqual(len(self.c.get("/api/security/audit-logs?username=nobody", headers=self.h["admin"]).json()), 0)
        self.assertEqual(self.c.get("/api/security/audit-logs?group=bad", headers=self.h["admin"]).status_code, 400)
        self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.h["pharmacist"]).status_code, 403)


if __name__ == "__main__":
    unittest.main()
