"""Backup safety: restore dry-run inspection, deep integrity check, end-to-end restore data proof.

Isolated temporary SQLite database. Backup files land in the app's fixed BACKUP_DIR, so each
test cleans up the files it created.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_baks_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'baks.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402



class _FreshAdmin:
    """Admin auth headers from a new login on every access: a restore ends all earlier sessions."""

    def __get__(self, obj, owner):
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = owner.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BackupSafetyTests(unittest.TestCase):
    admin = _FreshAdmin()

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

    def _cleanup(self, *names):
        for n in names:
            p = _dbm.BACKUP_DIR / n
            if p.exists():
                p.unlink()

    def _create(self):
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["filename"]

    def _cashier_id(self):
        users = self.client.get("/api/users", headers=self.admin).json()
        return next(u["id"] for u in users if u["username"] == "cashier")

    def test_dry_run_reports_contents_without_restoring(self):
        name = self._create()
        self.addCleanup(self._cleanup, name)
        r = self.client.post(f"/api/security/restore/{name}/dry-run", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["integrity"], "ok")
        self.assertIn("users", body["tables"])
        if _dbm.IS_SQLITE:
            self.assertGreaterEqual(body["counts"]["users"], 6)
        else:
            # a pg_dump custom backup lists tables but carries no row counts
            self.assertEqual(body["counts"], {})
        self.assertIn("audit_logs", body["tables"])

    def test_dry_run_rejects_a_corrupt_file(self):
        bad = "pharmacore_backup_20990101_000000_000000.db"
        (_dbm.BACKUP_DIR / bad).write_bytes(b"SQLite format 3\x00" + b"\x00" * 2048)
        self.addCleanup(self._cleanup, bad)
        r = self.client.post(f"/api/security/restore/{bad}/dry-run", headers=self.admin)
        self.assertEqual(r.status_code, 400, r.text)

    def test_restore_brings_back_the_exact_data(self):
        # deactivate the cashier, snapshot the good state first, then break it, then restore
        cid = self._cashier_id()
        name = self._create()
        self.addCleanup(self._cleanup, name)
        r = self.client.put(f"/api/users/{cid}", headers=self.admin, json={"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(f"/api/security/restore/{name}", headers=self.admin,
                             json={"confirm": name})
        self.assertEqual(r.status_code, 200, r.text)
        # after the restore the cashier is active again and can log in
        users = self.client.get("/api/users", headers=self.admin).json()
        cashier = next(u for u in users if u["username"] == "cashier")
        self.assertTrue(cashier["is_active"], "restore did not bring back the active flag")
        r = self.client.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
