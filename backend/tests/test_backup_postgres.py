"""PostgreSQL backup path: pg_dump/pg_restore integration in app.modules.platform.backups (subprocess mocked),
plus an opt-in real end-to-end test when PHARMACORE_TEST_PG points at a scratch database."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pg_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.core.database as dbm
from app.modules.platform import backups  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
import app.models  # noqa: E402,F401  registers every table before create_all
from app.modules.platform.seed import seed_database  # noqa: E402

TOC = """;
; Archive created at 2026-11-27
;
2128; 0 0 TABLE public users postgres
2129; 0 0 TABLE public medicines postgres
2130; 0 0 TABLE public audit_logs postgres
"""


class PgBackupUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # create_backup_file() reads the backup settings row, so the schema has to exist even though
        # pg_dump itself is mocked here. Without it the first read dies on "no such table: system_settings".
        Base.metadata.create_all(bind=engine)

    def setUp(self):
        # these tests assert plain .dump snapshots: never inherit a backup key from another module in the same process
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)
        self.addCleanup(patcher.stop)

    def test_create_backup_uses_pg_dump_custom_format(self):
        dest_holder = {}

        def fake_run(cmd, **kwargs):
            if cmd[1:] == ["--version"]:  # the version probe before the dump (#2314)
                return subprocess.CompletedProcess(cmd, 0, f"{cmd[0]} (PostgreSQL) 14.24 (Ubuntu)", "")
            self.assertEqual(cmd[0], "pg_dump")
            self.assertIn("--format=custom", cmd)
            dest = Path(cmd[cmd.index("--file") + 1])
            dest.write_bytes(b"PGDMP fake")
            dest_holder["path"] = dest
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(backups, "IS_SQLITE", False), \
             mock.patch.object(backups.shutil, "which", return_value="/usr/bin/pg_dump"), \
             mock.patch.object(backups.subprocess, "run", side_effect=fake_run):
            out = backups.create_backup_file()
        self.assertTrue(out.name.endswith(".dump"), out.name)
        self.assertTrue(out.name.startswith(backups.BACKUP_PREFIX))
        # pg_dump writes a side file that is moved into place only after it succeeded
        self.assertEqual(dest_holder["path"], out.with_name(out.name + ".partial"))
        self.assertTrue(out.exists())
        self.assertFalse(dest_holder["path"].exists())
        out.unlink()

    def test_pg_conn_drops_driver_suffix_and_keeps_password_out_of_the_url(self):
        from sqlalchemy.engine import make_url
        fake = mock.Mock(url=make_url("postgresql+psycopg2://u:p@db:5432/x"))
        with mock.patch.object(dbm, "engine", fake):
            url, env = backups._pg_conn()
        self.assertEqual(url, "postgresql://u@db:5432/x")
        self.assertEqual(env["PGPASSWORD"], "p")

    def test_pg_restore_drops_existing_objects(self):
        src = Path(tempfile.mkdtemp()) / "x.dump"
        src.write_bytes(b"PGDMP")
        with mock.patch.object(backups.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            backups.pg_restore_from(src)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "pg_restore")
        for flag in ("--clean", "--if-exists", "--no-owner"):
            self.assertIn(flag, cmd)
        # the archive is piped to stdin and never appears on the command line
        self.assertFalse(any(str(src) in c for c in cmd), cmd)
        self.assertIsNotNone(run.call_args[1].get("stdin"))

    def _restore_with(self, code, stderr):
        src = Path(tempfile.mkdtemp()) / "x.dump"
        src.write_bytes(b"PGDMP")
        with mock.patch.object(backups.subprocess, "run", return_value=subprocess.CompletedProcess([], code, "", stderr)):
            backups.pg_restore_from(src)

    def test_pg_restore_ignores_only_a_harmless_extension_comment_error(self):
        err = ("pg_restore: error: could not execute query: ERROR:  must be owner of extension plpgsql\n"
               "Command was: COMMENT ON EXTENSION plpgsql IS 'PL/pgSQL procedural language';\n"
               "pg_restore: warning: errors ignored on restore: 1\n")
        self._restore_with(1, err)  # must not raise

    def test_pg_restore_ignores_new_client_setting_unknown_to_an_older_server(self):
        err = ('pg_restore: error: could not execute query: ERROR:  unrecognized configuration parameter "transaction_timeout"\n'
               "Command was: SET transaction_timeout = 0;\n"
               "pg_restore: warning: errors ignored on restore: 1\n")
        self._restore_with(1, err)

    def test_pg_restore_setting_error_plus_real_error_still_fails(self):
        err = ('pg_restore: error: could not execute query: ERROR:  unrecognized configuration parameter "transaction_timeout"\n'
               "Command was: SET transaction_timeout = 0;\n"
               'pg_restore: error: could not execute query: ERROR:  relation "users" does not exist\n'
               "Command was: COPY public.users (id) FROM stdin;\n"
               "pg_restore: warning: errors ignored on restore: 2\n")
        with self.assertRaises(RuntimeError) as ctx:
            self._restore_with(1, err)
        self.assertIn("COPY public.users", str(ctx.exception))

    def test_pg_restore_real_error_fails_and_names_the_failing_object(self):
        err = ("pg_restore: error: could not execute query: ERROR:  relation \"users\" does not exist\n"
               "Command was: COPY public.users (id) FROM stdin;\n"
               "pg_restore: warning: errors ignored on restore: 1\n")
        with self.assertRaises(RuntimeError) as ctx:
            self._restore_with(1, err)
        self.assertIn('relation "users" does not exist', str(ctx.exception))
        self.assertIn("COPY public.users", str(ctx.exception))

    def test_pg_restore_warning_only_failure_still_fails(self):
        with self.assertRaises(RuntimeError):
            self._restore_with(1, "pg_restore: warning: errors ignored on restore: 1\n")

    def test_pg_dump_file_is_owner_only(self):
        import stat
        dest = TMP / "dump_perm.dump"

        def fake_run(cmd, **kw):
            if cmd[1:] == ["--version"]:  # the version probe before the dump (#2314)
                return subprocess.CompletedProcess(cmd, 0, f"{cmd[0]} (PostgreSQL) 14.24 (Ubuntu)", "")
            side = Path(cmd[cmd.index("--file") + 1])
            side.write_bytes(b"PGDMP")
            side.chmod(0o644)  # what pg_dump leaves under a normal umask
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(backups.subprocess, "run", side_effect=fake_run):
            backups.pg_dump_to(dest)
        if sys.platform == "win32":
            self.skipTest("POSIX 0o077 mode bits not enforced on Windows NTFS")
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode) & 0o077, 0)

    def test_failed_pg_dump_leaves_no_truncated_file_behind(self):
        dest = TMP / "dump_fail.dump"

        def fake_run(cmd, **kw):
            Path(cmd[cmd.index("--file") + 1]).write_bytes(b"PGDMP half")  # pg_dump died mid-way
            return subprocess.CompletedProcess(cmd, 1, "", "server closed the connection unexpectedly")

        with mock.patch.object(backups.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(RuntimeError):
                backups.pg_dump_to(dest)
        self.assertFalse(dest.exists())
        self.assertEqual(list(TMP.glob("dump_fail*")), [])

    def test_pg_inspect_reads_the_table_of_contents(self):
        with mock.patch.object(backups.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, TOC, "")):
            report = backups.inspect_backup(Path("/tmp/any.dump"))
        self.assertEqual(report["integrity"], "ok")
        self.assertIn("users", report["tables"])
        self.assertIn("medicines", report["tables"])

    def test_pg_inspect_rejects_a_broken_archive(self):
        with mock.patch.object(backups.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1, "", "pg_restore: error")):
            with self.assertRaises(ValueError):
                backups.inspect_backup(Path("/tmp/bad.dump"))

    def test_pg_dump_failure_is_a_clear_error(self):
        with mock.patch.object(backups, "IS_SQLITE", False), \
             mock.patch.object(backups.shutil, "which", return_value="/usr/bin/pg_dump"), \
             mock.patch.object(backups.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1, "", "connection refused")):
            with self.assertRaises(RuntimeError) as ctx:
                backups.create_backup_file()
        self.assertIn("connection refused", str(ctx.exception))


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class PgBackupIntegrationTests(unittest.TestCase):
    def setUp(self):
        # these tests assert plain .dump snapshots: never inherit a backup key from another module in the same process
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        os.environ.pop("PHARMACORE_BACKUP_KEY", None)
        self.addCleanup(patcher.stop)

    """Real end-to-end: backup, mutate, restore on a scratch PostgreSQL database."""

    def test_backup_and_restore_roundtrip(self):
        from sqlalchemy import create_engine, text
        url = os.environ["PHARMACORE_TEST_PG"]
        eng = create_engine(url, future=True)
        Base.metadata.create_all(bind=eng)
        from sqlalchemy.orm import sessionmaker
        S = sessionmaker(bind=eng)
        db = S()
        seed_database(db)
        db.close()
        with eng.connect() as c:
            n0 = c.execute(text("SELECT COUNT(*) FROM users")).scalar()
        with mock.patch.object(backups, "IS_SQLITE", False), \
             mock.patch.object(dbm.engine, "url", eng.url):
            dest = backups.create_backup_file()
            self.assertTrue(dest.name.endswith(".dump"))
            report = backups.inspect_backup(dest)
            self.assertIn("users", report["tables"])
            with eng.connect() as c:
                c.execute(text("UPDATE users SET is_active=false"))
                c.commit()
            backups.pg_restore_from(dest)
            dest.unlink()
        with eng.connect() as c:
            n1 = c.execute(text("SELECT COUNT(*) FROM users")).scalar()
            active = c.execute(text("SELECT COUNT(*) FROM users WHERE is_active")).scalar()
        self.assertEqual(n0, n1)
        self.assertGreater(active, 0)


if __name__ == "__main__":
    unittest.main()
