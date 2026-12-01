"""Backup filename containment: traversal, suffix and symlink escapes answer 404, never touch the filesystem.

Covers the CodeQL py/path-injection and py/command-line-injection fixes: every client-supplied
backup name goes through backups.resolve_backup_path (whitelist + realpath containment) before use.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bakpath_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bakpath.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.backups import resolve_backup_path  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class _FreshAdmin:
    def __get__(self, obj, owner):
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = owner.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}


BAD_NAMES = [
    "../../etc/passwd.db",          # parent traversal
    "..%2f..%2fetc%2fpasswd.db",    # encoded traversal
    "sub/dir.db",                   # separator
    "x.txt",                        # wrong suffix
    "plain",                        # no suffix
    ".hidden.db",                   # leading dot
    "-rf.db",                       # leading dash (option injection shape)
]


class BackupPathSafetyTests(unittest.TestCase):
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

    def test_resolve_backup_path_rejects_bad_names(self):
        for bad in BAD_NAMES + ["/etc/passwd", "", "a" * 300 + ".db"]:
            with self.assertRaises(ValueError, msg=bad):
                resolve_backup_path(_dbm.BACKUP_DIR, bad)

    def test_resolve_backup_path_rejects_symlink_escape(self):
        outside = TMP / "outside.db"
        outside.write_bytes(b"SQLite format 3\x00" + b"\x00" * 2048)
        link = _dbm.BACKUP_DIR / "link_escape.db"
        self.addCleanup(lambda: link.exists() and link.unlink())
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unsupported here")
        with self.assertRaises(ValueError):
            resolve_backup_path(_dbm.BACKUP_DIR, "link_escape.db")

    def test_bad_names_get_404_on_every_endpoint(self):
        for bad in BAD_NAMES + ["/etc/passwd"]:
            r = self.client.get(f"/api/security/backup/download/{bad}", headers=self.admin)
            self.assertEqual(r.status_code, 404, (bad, r.text))
            r = self.client.post(f"/api/security/restore/{bad}/dry-run", headers=self.admin)
            self.assertEqual(r.status_code, 404, (bad, r.text))
            r = self.client.post(f"/api/security/restore/{bad}", headers=self.admin,
                                 json={"confirm": bad})
            self.assertEqual(r.status_code, 404, (bad, r.text))

    def test_symlink_escape_gets_404_on_download(self):
        outside = TMP / "outside2.db"
        outside.write_bytes(b"SQLite format 3\x00" + b"\x00" * 2048)
        link = _dbm.BACKUP_DIR / "link_escape2.db"
        self.addCleanup(lambda: link.exists() and link.unlink())
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unsupported here")
        r = self.client.get("/api/security/backup/download/link_escape2.db", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text)

    def test_valid_name_still_works(self):
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["filename"]
        self.addCleanup(lambda: (_dbm.BACKUP_DIR / name).exists() and (_dbm.BACKUP_DIR / name).unlink())
        self.assertEqual(resolve_backup_path(_dbm.BACKUP_DIR, name).name, name)
        r = self.client.get(f"/api/security/backup/download/{name}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post(f"/api/security/restore/{name}/dry-run", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
