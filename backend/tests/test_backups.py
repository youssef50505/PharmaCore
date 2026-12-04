"""Backup & restore: server-side restore confirmation, audit trail, scheduled backups with retention.

Isolated temporary SQLite database. Backup files land in the app's fixed BACKUP_DIR, so each
test cleans up the files it created.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bak_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bak.db').as_posix()}"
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


class BackupTests(unittest.TestCase):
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
        r = cls.client.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        cls.cashier = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _cleanup(self, *names):
        for n in names:
            p = _dbm.BACKUP_DIR / n
            if p.exists():
                p.unlink()

    def _list(self):
        r = self.client.get("/api/security/backups", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return [b["filename"] for b in r.json()]

    def _create(self):
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["filename"]

    def test_backup_list_download_admin_only(self):
        name = self._create()
        try:
            self.assertIn(name, self._list())
            r = self.client.get(f"/api/security/backup/download/{name}", headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)
            if _dbm.IS_SQLITE:
                self.assertTrue(r.content.startswith(b"SQLite format 3"))
            else:  # postgres backups are pg_dump custom format
                self.assertTrue(r.content.startswith(b"PGDMP"), r.content[:8])
            for path in ("/api/security/backups", f"/api/security/backup/download/{name}"):
                self.assertEqual(self.client.get(path, headers=self.cashier).status_code, 403)
            self.assertEqual(self.client.post("/api/security/backup", headers=self.cashier).status_code, 403)
        finally:
            self._cleanup(name)

    def test_restore_needs_exact_confirmation(self):
        name = self._create()
        try:
            # no confirmation at all -> refused
            r = self.client.post(f"/api/security/restore/{name}", headers=self.admin)
            self.assertEqual(r.status_code, 409, r.text)
            # wrong confirmation text -> refused
            r = self.client.post(f"/api/security/restore/{name}", json={"confirm": "wrong"}, headers=self.admin)
            self.assertEqual(r.status_code, 409, r.text)
            # exact filename -> restored
            r = self.client.post(f"/api/security/restore/{name}", json={"confirm": name}, headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["status"], "restored")
            self._cleanup(r.json().get("safety_backup", ""))
        finally:
            self._cleanup(name)

    def test_restore_is_written_to_the_audit_log_of_the_restored_database(self):
        name = self._create()
        try:
            r = self.client.post(f"/api/security/restore/{name}", json={"confirm": name}, headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)
            self._cleanup(r.json().get("safety_backup", ""))
            r = self.client.get("/api/security/audit-logs?action=DATABASE_RESTORED", headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(any(name in (l["details"] + l["entity_id"]) for l in r.json()), r.json()[:2])
        finally:
            self._cleanup(name)

    def test_restore_rejects_a_broken_file(self):
        bad = _dbm.BACKUP_DIR / "pharmacore_backup_broken_test.db"
        bad.write_bytes(b"this is not sqlite")
        try:
            r = self.client.post("/api/security/restore/pharmacore_backup_broken_test.db",
                                 json={"confirm": "pharmacore_backup_broken_test.db"}, headers=self.admin)
            self.assertEqual(r.status_code, 400, r.text)
        finally:
            self._cleanup(bad.name)

    def test_scheduled_backup_creates_and_prunes(self):
        from app.modules.platform.backups import run_scheduled_backup_if_due

        before = set(self._list())
        # disabled by default -> nothing happens
        run_scheduled_backup_if_due()
        self.assertEqual(set(self._list()), before)

        def set_setting(key, value):
            r = self.client.put("/api/settings", json={"settings": {key: value}}, headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)

        set_setting("backup_auto_enabled", "true")
        set_setting("backup_interval_hours", "0")  # always due
        set_setting("backup_keep_last", "3")
        created = []
        try:
            for _ in range(4):
                run_scheduled_backup_if_due()
                time.sleep(0.02)  # distinct timestamps in the filenames
            names = [n for n in self._list() if n not in before]
            created = names
            self.assertLessEqual(len(names), 3, f"retention keep_last=3 not applied: {names}")
            self.assertGreaterEqual(len(names), 1)
        finally:
            set_setting("backup_auto_enabled", "false")
            self._cleanup(*created)

    def test_scheduled_backup_is_not_stopped_by_a_snapshot_dated_in_the_future(self):
        """A snapshot written while the server clock was ahead must not suspend the schedule."""
        from app.modules.platform.backups import run_scheduled_backup_if_due

        def set_setting(key, value):
            r = self.client.put("/api/settings", json={"settings": {key: value}}, headers=self.admin)
            self.assertEqual(r.status_code, 200, r.text)

        set_setting("backup_auto_enabled", "true")
        set_setting("backup_interval_hours", "24")
        set_setting("backup_keep_last", "3")
        ahead = _dbm.BACKUP_DIR / "pharmacore_backup_29990101_000000.db"
        ahead.write_bytes(b"x")
        when = time.time() + 5 * 86_400
        os.utime(ahead, (when, when))
        made = []
        try:
            first = run_scheduled_backup_if_due()
            self.assertIsNotNone(first, "a snapshot dated in the future must not stop the schedule")
            made.append(first)
            # and exactly one: the interval takes over instead of a backup on every tick
            self.assertIsNone(run_scheduled_backup_if_due(), "one backup per interval, not one per tick")
        finally:
            set_setting("backup_auto_enabled", "false")
            self._cleanup(ahead.name, *made)


if __name__ == "__main__":
    unittest.main()
