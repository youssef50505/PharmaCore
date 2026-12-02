"""Second backup destination (backup_second_dir): mirror, retention, and failure safety.

Isolated temporary SQLite database. Snapshots land in the app's fixed BACKUP_DIR; second
copies land in a per-test temp dir. Everything a test creates is cleaned up.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bak2_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bak2.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models.system_audit import SystemSetting  # noqa: E402
from app.modules.platform import backups  # noqa: E402
from app.modules.platform.backup_destinations import LocalDirDestination, second_destination  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _set_setting(key: str, value: str) -> None:
    db = SessionLocal()
    try:
        row = db.get(SystemSetting, key)
        if row is None:
            db.add(SystemSetting(key=key, value=value))
        else:
            row.value = value
        db.commit()
    finally:
        db.close()


class SecondDestinationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.second = Path(tempfile.mkdtemp(prefix="pharmacore_bak2_dest_"))
        _set_setting("backup_second_dir", "")
        _set_setting("backup_keep_last", "14")
        self._created = []

    def tearDown(self):
        _set_setting("backup_second_dir", "")
        for p in self._created:
            try:
                p.unlink()
            except OSError:
                pass
        for p in self.second.glob("pharmacore_backup_*"):
            p.unlink()

    def _create(self) -> Path:
        dest = backups.create_backup_file()
        self._created.append(dest)
        return dest

    def test_off_by_default_no_second_copy(self):
        primary_before = set(self.second.glob("*"))
        dest = self._create()
        self.assertTrue(dest.exists())
        self.assertEqual(set(self.second.glob("*")), set(primary_before))

    def test_mirror_copies_the_snapshot_byte_for_byte(self):
        _set_setting("backup_second_dir", str(self.second))
        dest = self._create()
        copies = list(self.second.glob("pharmacore_backup_*"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].name, dest.name)
        self.assertEqual(copies[0].read_bytes(), dest.read_bytes())

    def test_mirror_respects_keep_last_retention(self):
        _set_setting("backup_second_dir", str(self.second))
        _set_setting("backup_keep_last", "1")
        first = self._create()
        second = self._create()
        self.assertEqual([p.name for p in self.second.glob("pharmacore_backup_*")], [second.name])
        # The primary copy is untouched by the second destination's retention.
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())

    def test_unwritable_destination_never_fails_the_backup(self):
        blocker = TMP / "not_a_dir"
        blocker.write_text("a file, not a folder")
        _set_setting("backup_second_dir", str(blocker / "child"))
        dest = self._create()  # must not raise
        self.assertTrue(dest.exists())

    def test_relative_path_is_rejected_as_misconfigured(self):
        target = second_destination("relative/folder", backups.BACKUP_PREFIX, _dbm.BACKUP_DIR)
        self.assertIsNone(target)

    def test_same_as_primary_is_rejected_as_misconfigured(self):
        target = second_destination(str(_dbm.BACKUP_DIR), backups.BACKUP_PREFIX, _dbm.BACKUP_DIR)
        self.assertIsNone(target)

    def test_prune_only_touches_our_prefix(self):
        dest = LocalDirDestination(self.second, backups.BACKUP_PREFIX)
        foreign = self.second / "keep_me.txt"
        foreign.write_text("not a backup")
        for i in range(3):
            (self.second / f"{backups.BACKUP_PREFIX}2026010{i}_000000_000.db.enc").write_bytes(b"x")
        dest.prune(1)
        self.assertTrue(foreign.exists())
        self.assertEqual(len(list(self.second.glob(f"{backups.BACKUP_PREFIX}*"))), 1)


if __name__ == "__main__":
    unittest.main()
