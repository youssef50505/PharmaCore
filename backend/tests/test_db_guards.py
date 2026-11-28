"""Database-level guards: one open shift per branch (SQLite + PostgreSQL), no overlapping rota slots (PostgreSQL).
The migration must refuse, and change nothing, when existing rows already break a rule."""
import os
import random
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_guards_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.core import db_constraints as dc  # noqa: E402
from app.core.database import Base  # noqa: E402
from app import models  # noqa: E402,F401
from app.modules.hr.api.rota import _overlaps, _span  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
PREV = "0003_payroll_month_locks"
HEAD = "0004_one_open_shift_rota_guard"


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def run(engine, fn, *args):
    c = cfg()
    with engine.begin() as conn:
        c.attributes["connection"] = conn
        fn(c, *args)


def seed_basics(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO branches (id, name_en, name_ar, code) VALUES (1,'A','أ','A1'), (2,'B','ب','B1')"))
        conn.execute(text("INSERT INTO users (id, username, password_hash, full_name_en, full_name_ar, role, branch_id, is_active, token_version) "
                          "VALUES (1,'u1','x','U1','ي1','assistant',1,true,0), (2,'u2','x','U2','ي2','assistant',1,true,0)"))


def add_shift(conn, branch, status, opened="2026-11-27 08:00:00"):
    conn.execute(text("INSERT INTO shifts (branch_id, opened_by, opened_at, opening_cash, status) VALUES (:b,1,:o,0,:s)"),
                 {"b": branch, "o": opened, "s": status})


def table_has(engine, name):
    return any(i["name"] == name for i in inspect(engine).get_indexes("shifts"))


class OpenShiftIndexSqliteTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{(TMP / (uuid.uuid4().hex + '.db')).as_posix()}")
        Base.metadata.create_all(self.engine)
        seed_basics(self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_fresh_schema_has_the_index_and_rejects_a_second_open_shift(self):
        self.assertTrue(table_has(self.engine, dc.SHIFT_INDEX))
        with self.engine.begin() as conn:
            add_shift(conn, 1, "open")
            add_shift(conn, 1, "closed")  # closed shifts are unlimited
            add_shift(conn, 2, "open")    # other branch is independent
        with self.assertRaises(IntegrityError):
            with self.engine.begin() as conn:
                add_shift(conn, 1, "open")

    def test_migration_refuses_duplicate_open_shifts_and_changes_nothing(self):
        with self.engine.begin() as conn:
            conn.execute(text(f"DROP INDEX {dc.SHIFT_INDEX}"))
            add_shift(conn, 1, "open")
            add_shift(conn, 1, "open", "2026-11-27 09:00:00")
        run(self.engine, command.stamp, PREV)
        with self.assertRaises(Exception) as cm:
            run(self.engine, command.upgrade, "head")
        self.assertIn("branch 1 has 2 open shifts", str(cm.exception))
        self.assertIn("changed nothing", str(cm.exception))
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT count(*) FROM shifts")).scalar(), 2)
            self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), PREV)
        self.assertFalse(table_has(self.engine, dc.SHIFT_INDEX))
        # the owner closes one, runs it again, then the downgrade removes the index again
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE shifts SET status='closed' WHERE id=2"))
        run(self.engine, command.upgrade, "head")
        self.assertTrue(table_has(self.engine, dc.SHIFT_INDEX))
        run(self.engine, command.downgrade, PREV)
        self.assertFalse(table_has(self.engine, dc.SHIFT_INDEX))
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT count(*) FROM shifts")).scalar(), 2)

    def test_upgrade_is_idempotent_when_the_index_already_exists(self):
        run(self.engine, command.stamp, PREV)
        run(self.engine, command.upgrade, "head")
        self.assertTrue(table_has(self.engine, dc.SHIFT_INDEX))


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class PostgresGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = make_url(os.environ["PHARMACORE_TEST_PG"])
        cls.admin = create_engine(base, isolation_level="AUTOCOMMIT")
        cls.name = "guards_" + uuid.uuid4().hex[:8]
        with cls.admin.connect() as c:
            c.execute(text(f"CREATE DATABASE {cls.name}"))
        cls.url = base.set(database=cls.name)

    @classmethod
    def tearDownClass(cls):
        cls.admin.dispose()
        with create_engine(make_url(os.environ["PHARMACORE_TEST_PG"]), isolation_level="AUTOCOMMIT").connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {cls.name} WITH (FORCE)"))

    def fresh(self):
        eng = create_engine(self.url)
        with eng.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        Base.metadata.create_all(eng)
        seed_basics(eng)
        self.addCleanup(eng.dispose)
        return eng

    @staticmethod
    def has_constraint(eng):
        with eng.connect() as conn:
            return bool(conn.execute(text("SELECT 1 FROM pg_constraint WHERE conname=:n"), {"n": dc.ROTA_CONSTRAINT}).first())

    def slot(self, conn, user, wd, s, e):
        conn.execute(text("INSERT INTO rota_entries (user_id, weekday, start_time, end_time) VALUES (:u,:w,:s,:e)"),
                     {"u": user, "w": wd, "s": s, "e": e})

    def test_fresh_pg_schema_has_both_guards(self):
        eng = self.fresh()
        self.assertTrue(table_has(eng, dc.SHIFT_INDEX))
        self.assertTrue(self.has_constraint(eng))
        with self.assertRaises(IntegrityError):
            with eng.begin() as conn:
                add_shift(conn, 1, "open")
                add_shift(conn, 1, "open")

    def test_constraint_matches_the_application_overlap_rule(self):
        eng = self.fresh()
        rng = random.Random(7)

        def rnd():
            return f"{rng.randrange(24):02d}:{rng.choice([0, 15, 30, 45]):02d}"

        checked = 0
        for _ in range(250):
            wd1, wd2 = rng.randrange(7), rng.randrange(7)
            s1, e1, s2, e2 = rnd(), rnd(), rnd(), rnd()
            if s1 == e1 or s2 == e2:
                continue
            expected = _overlaps(_span(wd1, s1, e1), _span(wd2, s2, e2))
            with eng.begin() as conn:
                conn.execute(text("DELETE FROM rota_entries"))
                self.slot(conn, 1, wd1, s1, e1)
            try:
                with eng.begin() as conn:
                    self.slot(conn, 1, wd2, s2, e2)
                accepted = True
            except IntegrityError:
                accepted = False
            self.assertEqual(accepted, not expected, (wd1, s1, e1, wd2, s2, e2))
            checked += 1
        self.assertGreater(checked, 150)

    def test_other_employees_never_collide(self):
        eng = self.fresh()
        with eng.begin() as conn:
            self.slot(conn, 1, 0, "09:00", "17:00")
            self.slot(conn, 2, 0, "09:00", "17:00")
            self.slot(conn, 2, 6, "22:00", "06:00")  # wraps into Monday, only for user 2

    def test_migration_refuses_existing_overlaps_and_changes_nothing(self):
        eng = self.fresh()
        with eng.begin() as conn:
            conn.execute(text(dc.ROTA_DROP_SQL))
            conn.execute(text(f"DROP INDEX {dc.SHIFT_INDEX}"))
            self.slot(conn, 1, 2, "09:00", "13:00")
            self.slot(conn, 1, 2, "12:00", "16:00")
            add_shift(conn, 2, "open")
            add_shift(conn, 2, "open", "2026-11-27 10:00:00")
        run(eng, command.stamp, PREV)
        with self.assertRaises(Exception) as cm:
            run(eng, command.upgrade, "head")
        msg = str(cm.exception)
        self.assertIn("rota slots 1 and 2 of user 1 overlap", msg)
        self.assertIn("branch 2 has 2 open shifts", msg)
        with eng.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT count(*) FROM rota_entries")).scalar(), 2)
            self.assertEqual(conn.execute(text("SELECT count(*) FROM shifts")).scalar(), 2)
            self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), PREV)
        self.assertFalse(self.has_constraint(eng))
        self.assertFalse(table_has(eng, dc.SHIFT_INDEX))
        # fix the data by hand, upgrade works, downgrade removes both, data stays
        with eng.begin() as conn:
            conn.execute(text("UPDATE rota_entries SET start_time='13:00', end_time='17:00' WHERE id=2"))
            conn.execute(text("UPDATE shifts SET status='closed' WHERE id=2"))
        run(eng, command.upgrade, "head")
        self.assertTrue(self.has_constraint(eng))
        self.assertTrue(table_has(eng, dc.SHIFT_INDEX))
        run(eng, command.downgrade, PREV)
        self.assertFalse(self.has_constraint(eng))
        self.assertFalse(table_has(eng, dc.SHIFT_INDEX))
        with eng.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT count(*) FROM rota_entries")).scalar(), 2)

    def test_upgrade_is_idempotent_on_a_fresh_schema(self):
        eng = self.fresh()
        run(eng, command.stamp, PREV)
        run(eng, command.upgrade, "head")
        self.assertTrue(self.has_constraint(eng))


if __name__ == "__main__":
    unittest.main()
