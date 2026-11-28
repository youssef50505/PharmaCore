"""Backup encryption at rest: PHARMACORE_BACKUP_KEY encrypts snapshots; restore/download/dry-run
handle them; without the key an encrypted backup is a clear error, never a silent failure."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bake_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bake.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

KEY = "unit-test-backup-passphrase"



class _FreshAdmin:
    """Admin auth headers from a new login on every access: a restore ends all earlier sessions."""

    def __get__(self, obj, owner):
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = owner.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BackupEncryptionTests(unittest.TestCase):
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

    def setUp(self):
        os.environ["PHARMACORE_BACKUP_KEY"] = KEY

    def tearDown(self):
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)

    def _cleanup(self, *names):
        for n in names:
            p = _dbm.BACKUP_DIR / n
            if p.exists():
                p.unlink()

    def _create(self):
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["filename"]

    def test_backup_is_encrypted_when_key_is_set(self):
        name = self._create()
        self.addCleanup(self._cleanup, name)
        plain_ext = ".db" if _dbm.IS_SQLITE else ".dump"
        self.assertTrue(name.endswith(plain_ext + ".enc"), name)
        raw = (_dbm.BACKUP_DIR / name).read_bytes()
        plain_magic = b"SQLite format 3\x00" if _dbm.IS_SQLITE else b"PGDMP"
        self.assertFalse(raw.startswith(plain_magic), "encrypted backup leaks the plain database header")

    def test_encrypted_backup_restores_end_to_end(self):
        users = self.client.get("/api/users", headers=self.admin).json()
        cid = next(u["id"] for u in users if u["username"] == "cashier")
        name = self._create()
        self.addCleanup(self._cleanup, name)
        r = self.client.put(f"/api/users/{cid}", headers=self.admin, json={"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(f"/api/security/restore/{name}", headers=self.admin, json={"confirm": name})
        self.assertEqual(r.status_code, 200, r.text)
        users = self.client.get("/api/users", headers=self.admin).json()
        self.assertTrue(next(u for u in users if u["username"] == "cashier")["is_active"])
        r = self.client.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_encrypted_backup_without_key_is_a_clear_error(self):
        name = self._create()
        self.addCleanup(self._cleanup, name)
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)
        r = self.client.post(f"/api/security/restore/{name}/dry-run", headers=self.admin)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("key", r.json()["detail"].lower())
        r = self.client.post(f"/api/security/restore/{name}", headers=self.admin, json={"confirm": name})
        self.assertEqual(r.status_code, 400, r.text)

    def test_encrypted_backup_wrong_key_is_a_clear_error(self):
        name = self._create()
        self.addCleanup(self._cleanup, name)
        os.environ["PHARMACORE_BACKUP_KEY"] = "wrong-passphrase"
        r = self.client.post(f"/api/security/restore/{name}/dry-run", headers=self.admin)
        self.assertEqual(r.status_code, 400, r.text)

    def test_download_of_encrypted_backup_serves_the_plain_database(self):
        name = self._create()
        self.addCleanup(self._cleanup, name)
        r = self.client.get(f"/api/security/backup/download/{name}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        if _dbm.IS_SQLITE:
            self.assertEqual(r.content[:16], b"SQLite format 3\x00")
        else:
            self.assertTrue(r.content.startswith(b"PGDMP"), r.content[:8])
        self.assertIn(".db" if _dbm.IS_SQLITE else ".dump", r.headers.get("Content-Disposition", ""))


if __name__ == "__main__":
    unittest.main()
