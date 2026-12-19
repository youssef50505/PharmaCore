"""An interrupted restore must not leave a database that looks healthy and is not.

Measured on a 200k-invoice database: pg_restore --clean without --single-transaction, killed 2s in, left all 81
tables, every row and the right alembic revision with 0 of 171 foreign keys and 16 unique indexes gone - and the
database accepted a duplicate invoice number. Three things stop that: the restore runs in one transaction, the safety
copy's name is on disk before the swap starts, and the start-up guard refuses a database whose constraints are gone.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_interrupted_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import database as dbm  # noqa: E402
from app.modules.platform import backups  # noqa: E402


class MarkerTests(unittest.TestCase):
    """The way back has to survive the process that was writing it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="backups_"))
        self._orig = backups._backup_dir
        backups._backup_dir = lambda: self.dir

    def tearDown(self):
        backups._backup_dir = self._orig

    def test_no_marker_means_no_unfinished_restore(self):
        self.assertIsNone(backups.incomplete_restore())

    def test_the_marker_names_the_safety_copy_until_the_restore_finishes(self):
        backups.mark_restore_started("pre_restore_safety_1.dump", "pharmacore_backup_1.dump")
        found = backups.incomplete_restore()
        self.assertEqual(found["safety_backup"], "pre_restore_safety_1.dump")
        self.assertEqual(found["snapshot"], "pharmacore_backup_1.dump")
        self.assertTrue(found["started_at"])
        backups.clear_restore_marker()
        self.assertIsNone(backups.incomplete_restore())

    def test_a_corrupt_marker_still_says_a_restore_was_unfinished(self):
        (self.dir / backups.INCOMPLETE_RESTORE_MARKER).write_text("{not json", encoding="utf-8")
        found = backups.incomplete_restore()
        self.assertIsNotNone(found)
        self.assertIn("note", found)


class SingleTransactionTests(unittest.TestCase):
    """pg_restore must run the whole swap in one transaction, or a power cut leaves a half-restored database."""

    def test_pg_restore_from_asks_for_one_transaction(self):
        calls = []

        def fake(cmd, timeout, env, stdin=None):
            calls.append(cmd)

        archive = TMP / "some.dump"
        archive.write_bytes(b"PGDMP not really")
        with mock.patch.object(backups, "_run_pg_restore", fake), \
                mock.patch.object(backups, "_pg_conn", lambda: ("postgresql://x/y", {})):
            backups.pg_restore_from(archive)
        self.assertEqual(len(calls), 1)
        self.assertIn("--single-transaction", calls[0], calls[0])
        self.assertIn("--clean", calls[0])


PG = os.environ.get("PHARMACORE_TEST_PG")


@unittest.skipUnless(PG, "set PHARMACORE_TEST_PG to a PostgreSQL URL the tests may create databases on")
class InterruptedRestoreOnPostgresTests(unittest.TestCase):
    """The real thing: kill pg_restore half way and check what is left behind."""

    @classmethod
    def setUpClass(cls):
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        cls.base = make_url(PG)
        cls.name = f"pc_interrupted_{os.getpid()}"
        cls.url = cls.base.set(database=cls.name)
        admin = create_engine(cls.base.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{cls.name}"'))
            c.execute(text(f'CREATE DATABASE "{cls.name}"'))
        admin.dispose()
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                       cwd=str(Path(__file__).resolve().parent.parent),
                       env={**os.environ, "DATABASE_URL": cls.url.render_as_string(hide_password=False)},
                       check=True, capture_output=True)
        cls.dump = TMP / "interrupted.dump"
        dump = subprocess.run(["pg_dump", "--format=custom", "--file", str(cls.dump),
                               cls.url.render_as_string(hide_password=False)], capture_output=True, text=True)
        # A runner whose pg_dump is a different major version from the server refuses to dump ("server version: 16.x;
        # pg_dump version: 18.x"), and that is the runner's problem, not this behaviour's. The reason is kept so the
        # skip says why instead of hiding it, and the guard test below still runs - it needs no dump at all.
        cls.dump_error = None if dump.returncode == 0 else (dump.stderr or "").strip().splitlines()[-1:]
        if cls.dump_error:
            cls.dump = None

    @classmethod
    def tearDownClass(cls):
        from sqlalchemy import create_engine, text
        admin = create_engine(cls.base.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{cls.name}" WITH (FORCE)'))
        admin.dispose()

    def fks(self) -> int:
        from sqlalchemy import create_engine, text
        eng = create_engine(self.url)
        try:
            with eng.connect() as c:
                return c.execute(text("SELECT count(*) FROM pg_constraint WHERE contype = 'f'")).scalar()
        finally:
            eng.dispose()

    def kill_restore(self, extra: list[str]) -> None:
        proc = subprocess.Popen(["pg_restore", "--clean", "--if-exists", *extra,
                                 "--dbname", self.url.render_as_string(hide_password=False), str(self.dump)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import time
        time.sleep(1.0)
        proc.kill()
        proc.wait(timeout=30)

    def test_a_killed_restore_leaves_the_previous_database_whole(self):
        if not self.dump:
            self.skipTest(f"pg_dump could not dump this database here: {self.dump_error}")
        before = self.fks()
        self.assertGreater(before, 100, "the schema should carry its foreign keys")
        self.kill_restore(["--single-transaction"])
        self.assertEqual(self.fks(), before, "a killed restore must roll back, not leave the constraints half built")

    def test_the_guard_refuses_a_database_whose_constraints_are_gone(self):
        from sqlalchemy import create_engine, text
        from app.core.schema_guard import SchemaOutOfDate, assert_schema_current, missing_relations

        eng = create_engine(self.url)
        with eng.begin() as c:
            names = [r[0] for r in c.execute(text(
                "SELECT conname FROM pg_constraint WHERE contype = 'f' AND connamespace = current_schema()::regnamespace"))]
            for name in names:
                table = c.execute(text(
                    "SELECT conrelid::regclass::text FROM pg_constraint WHERE conname = :n"), {"n": name}).scalar()
                c.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))
        eng.dispose()
        self.assertEqual(self.fks(), 0)
        eng = create_engine(self.url)
        self.assertTrue(missing_relations(eng))
        # assert_schema_current checks the application's own engine, so point it at this database for the call.
        with mock.patch.object(dbm, "engine", eng):
            with self.assertRaises(SchemaOutOfDate):
                assert_schema_current()
        eng.dispose()


class RestoreIncompleteRouteTests(unittest.TestCase):
    """The endpoint the security screen reads: what it answers, and who may ask."""

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from app.core.database import Base, SessionLocal, engine
        from app.main import app
        from app.modules.platform.seed import seed_database

        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.dir = Path(tempfile.mkdtemp(prefix="route_backups_"))
        cls._orig = backups._backup_dir
        backups._backup_dir = lambda: cls.dir

    @classmethod
    def tearDownClass(cls):
        backups._backup_dir = cls._orig
        from app.core.database import engine

        engine.dispose()

    def login(self, user: str, password: str) -> dict:
        from app.core import security as sec

        sec.clear_failed_logins(f"login:{user}")
        r = self.client.post("/api/auth/login", json={"username": user, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_no_unfinished_restore_answers_null(self):
        backups.clear_restore_marker()
        r = self.client.get("/api/security/restore-incomplete", headers=self.login("admin", "admin123"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json())

    def test_an_unfinished_restore_names_the_snapshot_to_bring_back(self):
        backups.mark_restore_started("pre_restore_safety_9.dump", "pharmacore_backup_9.dump")
        try:
            r = self.client.get("/api/security/restore-incomplete", headers=self.login("admin", "admin123"))
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(body["safety_backup"], "pre_restore_safety_9.dump")
            self.assertEqual(body["snapshot"], "pharmacore_backup_9.dump")
            self.assertTrue(body["started_at"])
        finally:
            backups.clear_restore_marker()

    def test_only_the_owner_may_ask(self):
        backups.mark_restore_started("pre_restore_safety_9.dump", "pharmacore_backup_9.dump")
        try:
            r = self.client.get("/api/security/restore-incomplete", headers=self.login("cashier", "cash123"))
            self.assertEqual(r.status_code, 403, r.text)
        finally:
            backups.clear_restore_marker()
