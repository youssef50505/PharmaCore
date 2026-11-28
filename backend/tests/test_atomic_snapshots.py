"""A failed snapshot or restore never leaves a half-written file where a good one belongs."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_atomic_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'atomic.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.platform import backups  # noqa: E402


def make_db(path, value):
    c = sqlite3.connect(str(path))
    c.execute("CREATE TABLE t (v TEXT)")
    c.execute("INSERT INTO t VALUES (?)", (value,))
    c.commit()
    c.close()


def read(path):
    c = sqlite3.connect(str(path))
    try:
        return c.execute("SELECT v FROM t").fetchone()[0]
    finally:
        c.close()


class AtomicSnapshotTests(unittest.TestCase):
    def test_success_replaces_destination_and_leaves_no_side_file(self):
        src, dst = TMP / "s1.db", TMP / "d1.db"
        make_db(src, "new")
        make_db(dst, "old")
        backups.consistent_backup(src, dst)
        self.assertEqual(read(dst), "new")
        self.assertFalse((TMP / "d1.db.partial").exists())

    def test_failed_copy_keeps_existing_destination_intact(self):
        src, dst = TMP / "s2.db", TMP / "d2.db"
        make_db(src, "new")
        make_db(dst, "precious")
        real_connect = sqlite3.connect
        made = []

        class FailingSource:
            def __init__(self):
                self.real = real_connect(str(src))

            def backup(self, target):
                target.execute("CREATE TABLE half (x)")  # the copy got partway
                target.commit()
                raise sqlite3.OperationalError("disk full")

            def close(self):
                self.real.close()

        def fake_connect(path, *a, **k):
            conn = FailingSource() if str(path) == str(src) else real_connect(path, *a, **k)
            made.append(str(path))
            return conn

        with mock.patch.object(backups.sqlite3, "connect", side_effect=fake_connect):
            with self.assertRaises(sqlite3.OperationalError):
                backups.consistent_backup(src, dst)
        self.assertEqual(read(dst), "precious", "a failed copy must not touch the destination")
        self.assertFalse((TMP / "d2.db.partial").exists(), "the partial side file must be cleaned up")

    def test_failed_snapshot_never_creates_a_listed_backup(self):
        src, dst = TMP / "s3.db", TMP / "pharmacore_backup_x.db"
        make_db(src, "v")
        with mock.patch.object(backups.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                backups.consistent_backup(src, dst)
        self.assertFalse(dst.exists())
        self.assertFalse(Path(str(dst) + ".partial").exists())


if __name__ == "__main__":
    unittest.main()
