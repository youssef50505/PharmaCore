"""#2314 - a snapshot this server cannot restore is not a backup.

The version of the client that wrote a dump is recorded next to it, compared with the pg_restore installed here at
all three points (create, inspect/dry run, restore), and the answer is said per file in the backups list instead of
leaving the owner to meet pg_restore's English about an unsupported archive version on the worst day of the week.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bakver_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bakver.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TEST_BACKUP_DIR = TMP / "backups"  # conftest points app.core.database.BACKUP_DIR here before every module

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform import backups  # noqa: E402
from app.modules.platform.backups import (  # noqa: E402
    archive_restorability,
    recorded_dump_version,
    restorability,
    version_sidecar,
)
from app.modules.platform.seed import seed_database  # noqa: E402


def setUpModule():
    """One schema and one seeded owner for every class in this file: the upgrade and health cases run before the
    API class and need the same tables.

    Dropped first: a module that ran earlier in the same process may have left a different database behind (the
    first-run restore module replaces the whole file), and this file's owner has to be the one it seeded."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()


class _FreshAdmin:
    """Admin auth headers from a new login on every access: a restore ends all earlier sessions."""

    def __get__(self, obj, owner):
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = owner.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}


class VersionRuleTests(unittest.TestCase):
    """The rule itself: same major or newer reads the dump; older does not; unknown is not a yes."""

    def test_newer_client_reads_an_older_dump(self):
        self.assertEqual(archive_restorability("14.24", "17.2"), (True, ""))

    def test_same_major_is_not_a_mismatch(self):
        self.assertEqual(archive_restorability("14.24", "14.3"), (True, ""))
        self.assertEqual(archive_restorability("17.2", "17.2"), (True, ""))

    def test_older_client_is_refused(self):
        self.assertEqual(archive_restorability("17.2", "14.24"), (False, "client_older_than_backup"))

    def test_unrecorded_version_is_unknown_not_fine(self):
        self.assertEqual(archive_restorability(None, "14.24"), (None, "version_not_recorded"))

    def test_missing_client_is_unknown(self):
        self.assertEqual(archive_restorability("14.24", None), (None, "pg_restore_missing"))

    def test_sqlite_snapshot_needs_no_client(self):
        row = restorability(Path("pharmacore_backup_20260101_120000.db"))
        self.assertTrue(row["restorable"])
        self.assertIsNone(row["dump_version"])


class UpgradeCarveOutTests(unittest.TestCase):
    """An upgrade is not a destructive act: it takes the snapshot and moves, says so, and leaves a trail (#2314)."""

    def setUp(self):
        TEST_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        for f in TEST_BACKUP_DIR.iterdir():
            if f.is_file():
                f.unlink()

    def _dump(self):
        path = TEST_BACKUP_DIR / "pharmacore_backup_20261208_070000_000001.dump"
        path.write_bytes(b"PGDMP" + b"\x00" * 64)
        version_sidecar(path).write_text('{"pg_dump": "17.2"}', encoding="utf-8")
        return path

    def test_the_upgrade_takes_a_snapshot_it_cannot_restore_and_says_so(self):
        # A real Config, not a Mock: the PostgreSQL upgrade hands alembic the migration connection that carries
        # lock_timeout (a sale landing during the money conversion deadlocked the run), and a Mock cannot hold it.
        from alembic.config import Config
        from app.modules.platform import safe_upgrade

        path = self._dump()
        lines: list[str] = []
        db = SessionLocal()
        try:
            last = db.query(AuditLog.id).order_by(AuditLog.id.desc()).first()
        finally:
            db.close()
        before = last[0] if last else 0
        with mock.patch.object(safe_upgrade, "migration_state",
                               return_value={"state": "pending", "current": "abc", "head": "def", "pending": ["def"]}), \
             mock.patch.object(safe_upgrade, "_has_app_tables", return_value=True), \
             mock.patch.object(safe_upgrade, "create_backup_file", return_value=path) as made, \
             mock.patch.object(safe_upgrade, "_cfg", return_value=Config()), \
             mock.patch.object(safe_upgrade, "_revisions_after", return_value=["def"]), \
             mock.patch.object(safe_upgrade.command, "upgrade"), \
             mock.patch.object(backups, "pg_restore_version", lambda: "14.24"):
            code = safe_upgrade.run(out=lines.append)
        self.assertEqual(code, 0, "the upgrade must not be refused over the client versions")
        made.assert_called_once_with(allow_unrestorable=True)
        text = "\n".join(lines)
        self.assertIn("WARNING: this backup cannot be restored on this server", text)
        self.assertIn("مش هترجع على السيرفر ده", text)
        db = SessionLocal()
        try:
            row = (db.query(AuditLog)
                   .filter(AuditLog.action == "DATABASE_BACKUP_UNRESTORABLE", AuditLog.id > before)
                   .order_by(AuditLog.id.desc()).first())
        finally:
            db.close()
        self.assertIsNotNone(row, "the pre-upgrade snapshot that cannot be restored must be on the trail")
        self.assertIn("17.2", row.details)
        self.assertIn("14.24", row.details)
        self.assertEqual(row.severity, "warning")

    def test_a_restorable_upgrade_backup_says_nothing_extra(self):
        from alembic.config import Config
        from app.modules.platform import safe_upgrade

        path = self._dump()
        version_sidecar(path).write_text('{"pg_dump": "14.24"}', encoding="utf-8")
        lines: list[str] = []
        with mock.patch.object(safe_upgrade, "migration_state",
                               return_value={"state": "pending", "current": "abc", "head": "def", "pending": ["def"]}), \
             mock.patch.object(safe_upgrade, "_has_app_tables", return_value=True), \
             mock.patch.object(safe_upgrade, "create_backup_file", return_value=path), \
             mock.patch.object(safe_upgrade, "_cfg", return_value=Config()), \
             mock.patch.object(safe_upgrade, "_revisions_after", return_value=["def"]), \
             mock.patch.object(safe_upgrade.command, "upgrade"), \
             mock.patch.object(backups, "pg_restore_version", lambda: "14.24"):
            self.assertEqual(safe_upgrade.run(out=lines.append), 0)
        self.assertNotIn("WARNING", "\n".join(lines))


class HealthPanelTests(unittest.TestCase):
    def setUp(self):
        TEST_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        for f in TEST_BACKUP_DIR.iterdir():
            if f.is_file():
                f.unlink()

    def test_the_health_panel_says_the_newest_copy_is_not_restorable(self):
        from app.modules.platform import system_status

        path = TEST_BACKUP_DIR / "pharmacore_backup_20261208_071500_000001.dump"
        path.write_bytes(b"PGDMP" + b"\x00" * 64)
        version_sidecar(path).write_text('{"pg_dump": "17.2"}', encoding="utf-8")
        with mock.patch.object(backups, "pg_restore_version", lambda: "14.24"):
            row = system_status._last_backup()
        self.assertIs(row["restorable"], False)
        self.assertEqual(row["dump_version"], "17.2")
        self.assertEqual(row["restore_version"], "14.24")


class BackupVersionGuardTests(unittest.TestCase):
    admin = _FreshAdmin()

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        TEST_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        for f in TEST_BACKUP_DIR.iterdir():
            if f.is_file():
                f.unlink()
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)  # plain .dump files, no key inherited from another module
        # the PostgreSQL branch with the pg_dump process faked: no server here, but pg_dump_to, the rename, the
        # version record and every version decision are the real ones
        self.patch(backups, "IS_SQLITE", False)
        self.patch(backups, "_run_pg", self._fake_run_pg)
        self.patch(backups, "pg_dump_version", lambda: "17.2")
        self.patch(backups, "pg_restore_version", lambda: "14.24")

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def _fake_run_pg(cmd, timeout=600, env=None, stdin=None):
        if cmd[0] == "pg_dump":  # pg_dump --format=custom --file <path> <url>
            Path(cmd[cmd.index("--file") + 1]).write_bytes(b"PGDMP" + b"\x00" * 64)

    def _audit(self, action, after_id=0):
        db = SessionLocal()
        try:
            return (db.query(AuditLog).filter(AuditLog.action == action, AuditLog.id > after_id)
                    .order_by(AuditLog.id.desc()).first())
        finally:
            db.close()

    def _last_audit_id(self):
        db = SessionLocal()
        try:
            return db.query(AuditLog.id).order_by(AuditLog.id.desc()).first()[0]
        finally:
            db.close()

    def _dump_file(self, name, version):
        path = TEST_BACKUP_DIR / name
        path.write_bytes(b"PGDMP" + b"\x00" * 64)
        if version is not None:
            version_sidecar(path).write_text('{"pg_dump": "%s"}' % version, encoding="utf-8")
        return path

    # --- create -----------------------------------------------------------------------------------------------
    def test_create_is_refused_before_anything_is_written(self):
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "backup_unrestorable")
        # the server's own pair, not a file's: nothing was written, so nothing may read as a recorded version
        self.assertEqual(body["pg_dump_version"], "17.2")
        self.assertEqual(body["pg_restore_version"], "14.24")
        self.assertNotIn("dump_version", body)
        self.assertNotIn("restore_version", body)
        self.assertIn("Nothing was written", body["detail"])
        self.assertIn("17.2", body["detail"])
        self.assertIn("14.24", body["detail"])
        self.assertEqual([f.name for f in TEST_BACKUP_DIR.iterdir()], [])

    def test_the_override_takes_it_and_records_who_when_and_both_versions(self):
        r = self.client.post("/api/security/backup?allow_unrestorable=true", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIs(body["restorable"], False)
        self.assertEqual(body["dump_version"], "17.2")
        created = TEST_BACKUP_DIR / body["filename"]
        self.assertTrue(created.exists())
        self.assertEqual(recorded_dump_version(created), "17.2")  # the file carries the version it was written with
        line = self._audit("DATABASE_BACKUP_UNRESTORABLE")
        self.assertIsNotNone(line, "an override that leaves no trace is the defect this guard is about")
        self.assertEqual(line.severity, "warning")
        self.assertIn("17.2", line.details)
        self.assertIn("14.24", line.details)
        self.assertEqual(line.username, "admin")
        self.assertIsNotNone(line.created_at)

    def test_matching_clients_are_not_refused(self):
        self.patch(backups, "pg_restore_version", lambda: "17.4")
        before = self._last_audit_id()
        r = self.client.post("/api/security/backup", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["restorable"], True)
        self.assertIsNotNone(self._audit("DATABASE_BACKUP", before))
        self.assertIsNone(self._audit("DATABASE_BACKUP_UNRESTORABLE", before),
                          "a restorable backup must not be logged as an override")

    # --- the list ---------------------------------------------------------------------------------------------
    def test_the_list_says_restorable_per_file(self):
        self._dump_file("pharmacore_backup_20260101_120000.dump", "17.2")
        self._dump_file("pharmacore_backup_20260101_130000.dump", None)  # taken before the record existed
        r = self.client.get("/api/security/backups", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        rows = {row["filename"]: row for row in r.json()}
        newer = rows["pharmacore_backup_20260101_120000.dump"]
        self.assertIs(newer["restorable"], False)
        self.assertEqual(newer["dump_version"], "17.2")
        self.assertEqual(newer["restore_version"], "14.24")
        old = rows["pharmacore_backup_20260101_130000.dump"]
        self.assertIsNone(old["restorable"], "an unrecorded version must read as unknown, never as yes")

    # --- check and restore ------------------------------------------------------------------------------------
    def test_the_dry_run_names_both_versions_instead_of_pg_restore_words(self):
        self._dump_file("pharmacore_backup_20260101_140000.dump", "17.2")
        r = self.client.post("/api/security/restore/pharmacore_backup_20260101_140000.dump/dry-run",
                             headers=self.admin)
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "backup_client_too_old")
        self.assertIn("17.2", body["detail"])
        self.assertIn("14.24", body["detail"])
        self.assertNotIn("unsupported version", body["detail"].lower())

    def test_the_restore_is_refused_before_the_live_database_is_touched(self):
        self._dump_file("pharmacore_backup_20260101_150000.dump", "17.2")
        r = self.client.post("/api/security/restore/pharmacore_backup_20260101_150000.dump",
                             json={"confirm": "pharmacore_backup_20260101_150000.dump"}, headers=self.admin)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "backup_client_too_old")
        self.assertEqual(self.client.get("/api/security/backups", headers=self.admin).status_code, 200)

    # --- the record follows the file --------------------------------------------------------------------------
    def test_the_version_record_follows_the_file_through_encryption(self):
        from cryptography.fernet import Fernet
        os.environ["PHARMACORE_BACKUP_KEY"] = Fernet.generate_key().decode()
        path = self._dump_file("pharmacore_backup_20260101_160000.dump", "16.9")
        enc = backups.encrypt_backup(path)
        self.assertTrue(enc.name.endswith(".dump.enc"))
        self.assertFalse(version_sidecar(path).exists(), "a record left behind describes a file that is gone")
        self.assertEqual(recorded_dump_version(enc), "16.9")


if __name__ == "__main__":
    unittest.main()
