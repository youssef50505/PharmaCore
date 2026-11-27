"""Audit trail: driver create/update/deactivate are logged and visible under the drivers group."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drv_aud_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app.database import SessionLocal  # noqa: E402


class DriversAuditTests(unittest.TestCase):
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

    def _logs(self, **params):
        r = self.c.get("/api/security/audit-logs", headers=self.h["admin"], params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_driver_create_and_update_are_audited(self):
        r = self.c.post("/api/drivers", headers=self.h["pharmacist"], json={"name": "Karim D", "phone": "0100"})
        self.assertEqual(r.status_code, 200, r.text)
        did = r.json()["id"]
        r = self.c.put(f"/api/drivers/{did}", headers=self.h["admin"], json={"phone": "0111", "is_active": False})
        self.assertEqual(r.status_code, 200, r.text)

        created = [l for l in self._logs(action="DRIVER_CREATED") if str(l.get("entity_id")) == str(did)]
        self.assertEqual(len(created), 1, self._logs(action="DRIVER_CREATED"))
        self.assertEqual(created[0]["username"], "pharmacist")

        updated = [l for l in self._logs(action="DRIVER_UPDATED") if str(l.get("entity_id")) == str(did)]
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["username"], "admin")

    def test_drivers_group_filter(self):
        self.c.post("/api/drivers", headers=self.h["admin"], json={"name": "Group Test", "phone": ""})
        grouped = self._logs(group="drivers")
        self.assertGreaterEqual(len(grouped), 1, grouped)
        self.assertTrue(all(l["action"].startswith("DRIVER_") for l in grouped))


if __name__ == "__main__":
    unittest.main()
