"""Leftover temp files in BACKUP_DIR must never pass for backups, and decrypted copies stay private."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_baktmp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'baktmp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.modules.platform import backups  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

KEY = "unit-test-backup-passphrase"


class BackupTempFileTests(unittest.TestCase):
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

    def setUp(self):
        os.environ["PHARMACORE_BACKUP_KEY"] = KEY
        self.d = _dbm.BACKUP_DIR
        self.d.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)
        for p in self.d.glob(".*"):
            if p.is_file():
                p.unlink()
        for p in self.d.glob("pharmacore_backup_y.db.partial"):
            p.unlink()

    def _admin(self):
        from app.core import security as sec
        sec.clear_failed_logins("login:admin")
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_leftover_decrypted_copy_is_not_listed_downloaded_or_restorable(self):
        stale = self.d / ".decrypting_pharmacore_backup_20200101_000000_000000.db"
        stale.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
        self.assertNotIn(stale.name, [p.name for p in backups.list_backup_files()])
        h = self._admin()
        self.assertNotIn(stale.name, [b["filename"] for b in self.client.get("/api/security/backups", headers=h).json()])
        self.assertEqual(self.client.get(f"/api/security/backup/download/{stale.name}", headers=h).status_code, 404)
        self.assertEqual(self.client.post(f"/api/security/restore/{stale.name}/dry-run", headers=h).status_code, 404)

    def test_decrypted_temp_copy_is_owner_only(self):
        snap = self.d / "pharmacore_backup_20200101_000001_000000.db"
        backups.consistent_backup(backups.live_sqlite_path(), snap)
        enc = backups.encrypt_backup(snap)
        seen = {}
        real_unlink = Path.unlink

        def spy(self_, *a, **k):
            if self_.name.startswith(".decrypting_"):
                seen["mode"] = self_.stat().st_mode & 0o777
            return real_unlink(self_, *a, **k)

        with mock.patch.object(Path, "unlink", spy):
            backups.inspect_backup(enc)
        enc.unlink()
        if os.name == "posix":
            self.assertEqual(seen.get("mode"), 0o600)

    def test_encrypt_failure_leaves_plaintext_and_no_partial_enc(self):
        snap = self.d / "pharmacore_backup_20200101_000002_000000.db"
        backups.consistent_backup(backups.live_sqlite_path(), snap)
        with mock.patch.object(backups.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                backups.encrypt_backup(snap)
        self.assertTrue(snap.exists(), "plaintext must survive a failed encryption")
        self.assertFalse((self.d / (snap.name + ".enc")).exists())
        self.assertFalse((self.d / (snap.name + ".enc.partial")).exists())
        snap.unlink()

    def test_cleanup_removes_old_temp_files_only(self):
        old = self.d / ".decrypting_x.db"
        old.write_bytes(b"x")
        old_partial = self.d / "pharmacore_backup_y.db.partial"
        old_partial.write_bytes(b"x")
        fresh = self.d / ".decrypting_fresh.db"
        fresh.write_bytes(b"x")
        keep = self.d / "pharmacore_backup_20200101_000003_000000.db"
        keep.write_bytes(b"x")
        past = time.time() - 7200
        os.utime(old, (past, past))
        os.utime(old_partial, (past, past))
        removed = backups.cleanup_stale_temp_files()
        self.assertIn(old.name, removed)
        self.assertIn(old_partial.name, removed)
        self.assertNotIn(fresh.name, removed)
        self.assertNotIn(keep.name, removed)
        self.assertTrue(fresh.exists() and keep.exists())
        keep.unlink()


if __name__ == "__main__":
    unittest.main()
