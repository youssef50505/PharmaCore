"""Automated SQLite restore drill: executes the steps of docs/restore-drill.md (SQLite section)
through the API, exactly as the runbook tells the owner to do them by hand:

record numbers -> backup -> break something on purpose -> restore -> every number matches,
the deliberate change is gone, pre-restore sessions are dead, owner and cashier can log in.

A backup that was never restored is not a backup; this pins the documented procedure so a
refactor cannot silently break the path the runbook promises.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drill_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drill.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RestoreDrillSqlite(unittest.TestCase):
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

    def _login(self, username, password):
        from app.core import security as _sec
        _sec.clear_failed_logins(f"login:{username}")
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _numbers(self, h):
        meds = self.client.get("/api/medicines", headers=h)
        users = self.client.get("/api/users", headers=h)
        branches = self.client.get("/api/branches", headers=h)
        self.assertEqual(meds.status_code, 200, meds.text)
        return {
            "medicines": len(meds.json()),
            "users": len(users.json()),
            "branches": len(branches.json()),
            "active_usernames": sorted(u["username"] for u in users.json() if u["is_active"]),
        }

    def test_runbook_sqlite_drill(self):
        admin = self._login("admin", "admin123")

        # runbook step 1: record the numbers
        before = self._numbers(admin)
        self.assertGreater(before["medicines"], 0)

        # step 2: take the backup (the in-app button's endpoint, as the runbook says)
        r = self.client.post("/api/security/backup", headers=admin)
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["filename"]
        self.addCleanup(lambda: (_dbm.BACKUP_DIR / name).unlink(missing_ok=True))
        self.assertGreater((_dbm.BACKUP_DIR / name).stat().st_size, 2048, "backup file must not be empty (runbook step 3)")

        # step 4: break something on purpose (deactivate the cashier, add a medicine)
        users = self.client.get("/api/users", headers=admin).json()
        cashier_id = next(u["id"] for u in users if u["username"] == "cashier")
        r = self.client.put(f"/api/users/{cashier_id}", headers=admin, json={"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/medicines", headers=admin, json={
            "name": "DRILL-DELETE-ME", "name_en": "DRILL-DELETE-ME", "name_ar": "دواء التمرين",
            "barcode": "DRILL-DELETE-ME", "selling_price": 1.0, "purchase_price": 0.5,
        })
        self.assertIn(r.status_code, (200, 201), r.text)
        broken = self._numbers(admin)
        self.assertNotEqual(broken["medicines"], before["medicines"])
        self.assertNotIn("cashier", broken["active_usernames"])

        # step 5: restore, with the exact-confirmation the endpoint demands
        r = self.client.post(f"/api/security/restore/{name}", headers=admin, json={"confirm": "wrong"})
        self.assertNotEqual(r.status_code, 200, "restore without the exact filename must be refused")
        r = self.client.post(f"/api/security/restore/{name}", headers=admin, json={"confirm": name})
        self.assertEqual(r.status_code, 200, r.text)

        # step 7 (second half): the pre-restore session is dead
        r = self.client.get("/api/users", headers=admin)
        self.assertEqual(r.status_code, 401, "a pre-restore token must not survive the restore")

        # step 7: sign in again and compare every recorded number
        admin2 = self._login("admin", "admin123")
        after = self._numbers(admin2)
        self.assertEqual(after, before, "the restored database must match the recorded numbers exactly")

        # step 8: a non-owner role can log in too
        self._login("cashier", "cash123")


if __name__ == "__main__":
    unittest.main()
