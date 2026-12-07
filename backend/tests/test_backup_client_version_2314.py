"""#2314: a snapshot is a backup only once it has been read back.

One host, one upgrade: pg_dump was updated to 18.7 and pg_restore stayed at 16.16. Every scheduled backup wrote a
file, listed it as an ordinary backup, and every restore of it failed with "unsupported version (1.16) in file
header" - reported to the owner as "Backup file is corrupted". These tests lock down the four conditions:

1. a snapshot that cannot be read back is deleted and the failure names the real reason;
2. a mismatched client pair is refused before anything is written, with both versions in the message;
3. the restore path reads the snapshot's recorded client version and says "made with X, read by Y";
4. after a failure no file is left in the backup folder and the route does not answer 200.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bk2314_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'bk2314.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.errors import ApiError  # noqa: E402
from app.modules.platform import backup_service  # noqa: E402
from app.modules.platform import backups as bk  # noqa: E402

GOOD_TOC = """;
; Archive created at 2026-12-07 21:00:00
;
3; 2615 16384 TABLE public users postgres
4; 2615 16384 TABLE public medicines postgres
"""


def _which(name):
    return f"/usr/bin/{name}"


def _runner(dump_version, restore_version, list_rc=0, list_stderr="", list_stdout=GOOD_TOC):
    """A subprocess.run stand-in: --version answers per tool, --list answers as told."""

    def run(cmd, **kwargs):
        tool = Path(str(cmd[0])).name
        if "--version" in cmd:
            version = {"pg_dump": dump_version, "pg_restore": restore_version}.get(tool, "")
            return subprocess.CompletedProcess(cmd, 0, f"{tool} (PostgreSQL) {version}\n", "")
        if tool == "pg_restore" and "--list" in cmd:
            return subprocess.CompletedProcess(cmd, list_rc, list_stdout if list_rc == 0 else "", list_stderr)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return run


class BackupClientVersionTests(unittest.TestCase):
    def setUp(self):
        self.bdir = TMP / f"backups_{self._testMethodName}"
        self.bdir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: [p.unlink() for p in self.bdir.iterdir() if p.is_file()])

    def _patches(self, **runner_kwargs):
        return [
            mock.patch.object(bk, "IS_SQLITE", False),
            mock.patch.object(bk.shutil, "which", _which),
            mock.patch.object(bk.subprocess, "run", _runner(**runner_kwargs)),
            mock.patch.object(bk._db, "BACKUP_DIR", self.bdir),
            mock.patch.object(bk, "_mirror_to_second_destination", lambda dest: None),
        ]

    def _start(self, patches):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _dump(self, dest):
        Path(dest).write_bytes(b"PGDMP" + b"\x00" * 64)

    def _files(self):
        return sorted(p.name for p in self.bdir.iterdir() if p.is_file())

    # 1 + 4: the write happened, the read-back failed, nothing stays behind and the route says 500.
    def test_unreadable_snapshot_is_deleted_and_no_200(self):
        self._start(self._patches(
            dump_version="18.7", restore_version="18.7", list_rc=1,
            list_stderr="pg_restore: error: could not read input file: bad magic\n",
        ))
        with mock.patch.object(bk, "pg_dump_to", self._dump):
            with self.assertRaises(RuntimeError) as ctx:
                bk.create_backup_file()
        message = str(ctx.exception)
        self.assertIn("deleted", message)
        self.assertIn("bad magic", message)  # the real reason, not "backup failed"
        self.assertEqual(self._files(), [], f"a failed backup left files behind: {self._files()}")
        # and the route contract: 500 backup_failed carrying that sentence, never 200
        with mock.patch.object(bk, "pg_dump_to", self._dump):
            with self.assertRaises(ApiError) as api:
                backup_service.create_backup(None, None)
        self.assertEqual(api.exception.status_code, 500)
        self.assertEqual(api.exception.code, "backup_failed")
        self.assertIn("deleted", api.exception.detail)
        self.assertEqual(self._files(), [])

    # 2: two different client versions are refused before a byte is written.
    def test_mismatched_clients_refused_with_both_versions(self):
        self._start(self._patches(dump_version="18.7", restore_version="16.16"))
        with mock.patch.object(bk, "pg_dump_to", side_effect=AssertionError("pg_dump must not run")):
            with self.assertRaises(RuntimeError) as ctx:
                bk.create_backup_file()
        message = str(ctx.exception)
        self.assertIn("18.7", message)
        self.assertIn("16.16", message)
        self.assertIn("pg_dump", message)
        self.assertIn("pg_restore", message)
        self.assertEqual(self._files(), [])
        self.assertFalse(bk.pg_tools_available())
        with self.assertRaises(ApiError) as api:
            backup_service.create_backup(None, None)
        self.assertEqual(api.exception.code, "backup_failed")
        self.assertIn("16.16", api.exception.detail)

    # 3: a good file written by another client is not "corrupted": both versions are named.
    def test_restore_message_names_writer_and_reader(self):
        plain = self.bdir / "pharmacore_backup_20261207_210000_000000.dump"
        plain.write_bytes(b"PGDMP" + b"\x00" * 64)
        bk._metadata_path(plain).write_text(json.dumps({"pg_client": "18.7"}), encoding="utf-8")
        self._start(self._patches(
            dump_version="16.16", restore_version="16.16", list_rc=1,
            list_stderr="pg_restore: error: unsupported version (1.16) in file header\n",
        ))
        with self.assertRaises(ValueError) as ctx:
            bk._inspect_plain_backup(plain)
        message = str(ctx.exception)
        self.assertIn("18.7", message)
        self.assertIn("16.16", message)
        self.assertIn("not damaged", message)
        self.assertNotIn("corrupted", message)

    # the other half of condition 2: matching clients still take a backup, and it records who wrote it.
    def test_matching_clients_still_back_up_and_record_the_client(self):
        self._start(self._patches(dump_version="18.7", restore_version="18.7"))
        with mock.patch.object(bk, "pg_dump_to", self._dump):
            dest = bk.create_backup_file()
        self.assertTrue(dest.exists())
        self.assertEqual(bk.backup_metadata(dest).get("pg_client"), "18.7")
        self.assertTrue(bk.pg_tools_available())

    # an enabled schedule that cannot run must not look like "nothing was due"
    def test_scheduled_backup_reports_the_refusal_once(self):
        self._start(self._patches(dump_version="18.7", restore_version="16.16"))
        trail = []

        class _Query:
            def __init__(self, rows): self.rows = rows
            def filter(self, *a, **k): return self
            def first(self): return self.rows[0] if self.rows else None

        class _DB:
            def __init__(self): self.rows = []
            def add(self, row): self.rows.append(row)
            def commit(self): pass
            def close(self): pass
            def query(self, *a): return _Query(self.rows)

        db = _DB()

        def _record(*args, **kwargs):  # what log_audit does that matters here: the row lands in the table
            trail.append((args, kwargs))
            db.add(object())

        with mock.patch.object(bk, "SessionLocal", lambda: db), \
             mock.patch.object(bk, "_scheduled_settings", lambda session: (True, 24.0, 14)), \
             mock.patch.object(bk, "log_audit", _record):
            self.assertIsNone(bk.run_scheduled_backup_if_due())
            self.assertIsNone(bk.run_scheduled_backup_if_due())
        self.assertEqual(len(trail), 1, f"the refusal was recorded {len(trail)} times instead of once")
        args, kwargs = trail[0]
        self.assertEqual(args[1], "SCHEDULED_BACKUP_FAILED")
        self.assertIn("16.16", args[4])
        self.assertEqual(kwargs.get("severity"), "critical")
        self.assertEqual(self._files(), [])

    # same major, different minor: the archive format matches, so the backup runs and the difference is a warning.
    def test_minor_difference_passes_with_a_warning(self):
        self._start(self._patches(dump_version="18.6", restore_version="18.7"))
        with mock.patch.object(bk, "pg_dump_to", self._dump):
            with self.assertLogs("app.modules.platform.backups", level="WARNING") as logs:
                dest = bk.create_backup_file()
        self.assertTrue(dest.exists())
        meta = bk.backup_metadata(dest)
        self.assertEqual(meta.get("pg_client"), "18.6")
        self.assertEqual(meta.get("pg_restore"), "18.7")
        self.assertTrue(any("18.6" in line and "18.7" in line for line in logs.output), logs.output)
        self.assertTrue(bk.pg_tools_available())

    def test_missing_client_is_named(self):
        with mock.patch.object(bk.shutil, "which", lambda name: None if name == "pg_restore" else f"/usr/bin/{name}"):
            message = bk.pg_tools_mismatch()
        self.assertIn("pg_restore", message)
        self.assertIn("not found", message)


if __name__ == "__main__":
    unittest.main()
