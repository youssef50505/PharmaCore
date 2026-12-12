"""The database password must reach pg_dump/pg_restore through the environment, never on the command line
(argv is readable by every process on the host via ps / /proc)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.engine import make_url  # noqa: E402

import app.core.database as dbm
from app.modules.platform import backups  # noqa: E402

SECRET = "s3cr3t/pa:ss@word"


class PgPasswordTests(unittest.TestCase):
    def _run(self, fn, *a):
        fake = mock.Mock(url=make_url("postgresql+psycopg2://u:" + "s3cr3t%2Fpa%3Ass%40word" + "@db:5432/x"))
        def fake_run(cmd, **kw):
            if "--file" in cmd:  # pg_dump writes its side file, which is then moved into place
                Path(cmd[cmd.index("--file") + 1]).write_bytes(b"PGDMP")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(dbm, "engine", fake), \
             mock.patch.object(backups.subprocess, "run", side_effect=fake_run) as run:
            fn(*a)
        # the version probes (pg_dump --version / pg_restore --version, #2314) are not the call under test:
        # they carry no connection and no password, so the assertion is about the dump/restore argv itself
        real = [c for c in run.call_args_list if "--version" not in c[0][0]]
        return real[-1]

    def _check(self, call):
        cmd = call[0][0]
        self.assertFalse(any(SECRET in c or "s3cr3t" in c for c in cmd), cmd)
        self.assertEqual(call[1]["env"]["PGPASSWORD"], SECRET)
        self.assertIn("postgresql://u@db:5432/x", cmd)

    def test_dump_keeps_password_off_argv(self):
        self._check(self._run(backups.pg_dump_to, Path(tempfile.mkdtemp()) / "x.dump"))

    def test_restore_keeps_password_off_argv(self):
        src = Path(tempfile.mkdtemp()) / "x.dump"
        src.write_bytes(b"PGDMP")
        call = self._run(backups.pg_restore_from, src)
        self._check(call)
        # the archive goes to pg_restore's stdin, never onto the command line
        self.assertFalse(any(str(src) in c for c in call[0][0]), call[0][0])
        self.assertIsNotNone(call[1].get("stdin"))

    def test_no_password_url_sets_no_env_password(self):
        fake = mock.Mock(url=make_url("postgresql://u@db/x"))
        with mock.patch.object(dbm, "engine", fake):
            url, env = backups._pg_conn()
        self.assertEqual(url, "postgresql://u@db/x")
        self.assertNotIn("PGPASSWORD", env)


if __name__ == "__main__":
    unittest.main()
