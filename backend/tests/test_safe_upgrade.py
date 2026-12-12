"""app.modules.platform.safe_upgrade: backup first, then upgrade; a stopped migration leaves data alone and says so."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_safeup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alembic import command  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

from app.core import database as dbm, db_constraints as dc
from app.modules.platform import safe_upgrade as su  # noqa: E402
from app.core.database import Base  # noqa: E402
from app import models  # noqa: E402,F401
from sqlalchemy import create_engine  # noqa: E402

# One-process runs: app.database was imported by whichever test file ran first, so its engine may
# point at another file's database. Give this module its own engine and swap it in everywhere
# the old one was imported by name; tearDownModule puts the old one back.
_ORIGINAL = dbm.engine
engine = create_engine(f"sqlite:///{(TMP / 'app.db').as_posix()}", connect_args={"check_same_thread": False})
_PATCHED = []


def setUpModule():
    _ORIGINAL.dispose()
    engine.dispose()
    for mod in list(sys.modules.values()):
        if mod is not None and getattr(mod, "engine", None) is _ORIGINAL and mod.__name__.split(".")[0] in ("app", "migrations", "env"):
            _PATCHED.append(mod)
            mod.engine = engine
    dbm.SessionLocal.configure(bind=engine)


def tearDownModule():
    engine.dispose()
    _ORIGINAL.dispose()
    dbm.SessionLocal.configure(bind=_ORIGINAL)
    for mod in _PATCHED:
        mod.engine = _ORIGINAL
    _PATCHED.clear()

BACKUPS = TMP / "backups"
BACKUPS.mkdir()
TEST_BACKUP_DIR = BACKUPS
dbm.BACKUP_DIR = BACKUPS


def messages():
    lines = []
    return lines, lines.append


def backups():
    return sorted(BACKUPS.glob("*"))


class SafeUpgradeTests(unittest.TestCase):
    def setUp(self):
        engine.dispose()
        _ORIGINAL.dispose()
        dbm.engine.dispose()
        for p in list(TMP.glob("app.db*")):
            p.unlink()
        for p in backups():
            p.unlink()

    def tearDown(self):
        engine.dispose()
        _ORIGINAL.dispose()
        dbm.engine.dispose()

    def legacy_db(self, stamp=None):
        Base.metadata.create_all(engine)
        with engine.begin() as c:
            c.execute(text(f"DROP INDEX {dc.SHIFT_INDEX}"))
            c.execute(text("INSERT INTO branches (id, name_en, name_ar, code) VALUES (1,'A','أ','A1')"))
            c.execute(text("INSERT INTO users (id, username, password_hash, full_name_en, full_name_ar, role, branch_id, is_active, token_version) "
                           "VALUES (1,'u1','x','U1','ي1','admin',1,1,0)"))
        if stamp:
            with engine.begin() as c:
                cfg = su._cfg()
                cfg.attributes["connection"] = c
                command.stamp(cfg, stamp)

    def open_shifts(self, n):
        with engine.begin() as c:
            for i in range(n):
                c.execute(text("INSERT INTO shifts (branch_id, opened_by, opened_at, opening_cash, status) VALUES (1,1,'2026-11-27 08:00:00',0,'open')"))

    def has_index(self):
        return any(i["name"] == dc.SHIFT_INDEX for i in inspect(engine).get_indexes("shifts"))

    def test_check_changes_nothing_and_takes_no_backup(self):
        self.legacy_db(stamp="0003_payroll_month_locks")
        lines, out = messages()
        self.assertEqual(su.run(check_only=True, out=out), 0)
        self.assertEqual(backups(), [])
        self.assertFalse(self.has_index())
        self.assertIn("Not up to date", " ".join(lines))

    def test_a_database_from_a_newer_version_is_refused_with_a_plain_message(self):
        self.legacy_db()
        with engine.begin() as c:
            c.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
            c.execute(text("DELETE FROM alembic_version"))
            c.execute(text("INSERT INTO alembic_version VALUES ('9999_from_the_future')"))
        from app.modules.platform.system_status import migration_state
        self.assertEqual(migration_state()["state"], "newer_database")
        lines, out = messages()
        self.assertEqual(su.run(out=out), 1)
        self.assertEqual(backups(), [])  # refused before anything was touched
        text_out = " ".join(lines)
        self.assertIn("newer version", text_out)
        self.assertIn("Can't locate revision", text_out)  # the desktop shell keys its "database is newer" screen on this
        self.assertIn("Nothing was changed", text_out)
        with engine.connect() as c:
            self.assertEqual(c.execute(text("SELECT version_num FROM alembic_version")).scalar(), "9999_from_the_future")

    def test_upgrade_takes_a_backup_first_then_applies(self):
        self.legacy_db(stamp="0003_payroll_month_locks")
        lines, out = messages()
        self.assertEqual(su.run(out=out), 0, lines)
        self.assertEqual(len(backups()), 1)
        self.assertTrue(self.has_index())
        self.assertEqual(su.migration_state()["state"], "up_to_date")
        again, out2 = messages()
        self.assertEqual(su.run(out=out2), 0)
        self.assertEqual(len(backups()), 1)  # up to date: no second backup
        self.assertIn("Already up to date", " ".join(again))

    def test_stopped_migration_keeps_data_and_the_backup_is_the_way_back(self):
        self.legacy_db(stamp="0003_payroll_month_locks")
        self.open_shifts(2)
        lines, out = messages()
        self.assertEqual(su.run(out=out), 1)
        text_out = " ".join(lines)
        self.assertIn("branch 1 has 2 open shifts", text_out)
        self.assertIn("Nothing was deleted", text_out)
        self.assertEqual(len(backups()), 1)
        with engine.connect() as c:
            self.assertEqual(c.execute(text("SELECT count(*) FROM shifts")).scalar(), 2)
        self.assertEqual(su.migration_state()["current"], "0003_payroll_month_locks")
        self.assertFalse(self.has_index())
        with engine.begin() as c:
            c.execute(text("UPDATE shifts SET status='closed' WHERE id=2"))
        again, out2 = messages()
        self.assertEqual(su.run(out=out2), 0, again)
        self.assertTrue(self.has_index())

    def test_blocked_upgrade_names_the_revision_the_database_is_really_at(self):
        """An upgrade that stops at 0060 must not report the revision it started from.

        SQLite commits each migration on its own, so 0058 and 0059 are on disk when 0060 refuses. Telling the owner
        the database is still at 0057 sends them to a backup they do not need; the message must name 0059.
        """
        cfg = su._cfg()
        command.upgrade(cfg, "0057_fold_search_indexes")
        with engine.begin() as c:
            c.execute(text("INSERT INTO branches (id, name_en, name_ar, code) VALUES (1,'A','أ','A1')"))
            c.execute(text("INSERT INTO medicines (id, name_en, name_ar, barcode, purchase_price, selling_price) "
                           "VALUES (1,'M','م','6221000000017',1,2)"))
            # An install created by an older version carries this row: 2.0.5 had no rule on loose_units, so the
            # negative value is in the data even though today's model declares the check. Write it the same way.
            c.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
            c.execute(text("INSERT INTO medicine_batches (id, medicine_id, branch_id, batch_number, expiry_date, quantity, "
                           "loose_units, initial_quantity, purchase_price) VALUES (1,1,1,'B1','2027-01-01',5,-2,5,1)"))
            c.exec_driver_sql("PRAGMA ignore_check_constraints=OFF")
        lines, out = messages()
        self.assertEqual(su.run(out=out), 1)
        text_out = " ".join(lines)
        actual = su.migration_state()["current"]
        self.assertEqual(actual, "0059_party_opening_balances")  # 0058 and 0059 really are applied
        self.assertIn(f"Database revision is now: {actual}", text_out)
        self.assertNotIn("Database revision is now: 0057", text_out)
        self.assertIn("Nothing was deleted", text_out)
        self.assertIn("re-running it is safe", text_out)
        self.assertIn("loose_units >= 0", text_out)
        with engine.begin() as c:
            c.execute(text("UPDATE medicine_batches SET loose_units=0 WHERE id=1"))
        again, out2 = messages()
        self.assertEqual(su.run(out=out2), 0, again)
        # the newest migration in the tree, not a name typed here: this assertion broke on every PR the moment
        # migration 0065 landed, because a hardcoded head goes stale as soon as anyone adds a migration
        self.assertEqual(su.migration_state()["current"], su.migration_state()["head"])

    def test_untracked_existing_database_is_stamped_then_upgraded(self):
        self.legacy_db(stamp=None)
        self.assertEqual(su.migration_state()["state"], "not_tracked")
        lines, out = messages()
        self.assertEqual(su.run(out=out), 0, lines)
        self.assertIn("stamped at 0001_baseline", " ".join(lines))
        self.assertEqual(len(backups()), 1)
        self.assertTrue(self.has_index())
        self.assertEqual(su.migration_state()["state"], "up_to_date")

    def test_empty_database_needs_no_backup(self):
        lines, out = messages()
        self.assertEqual(su.run(out=out), 0, lines)
        self.assertEqual(backups(), [])
        self.assertEqual(su.migration_state()["state"], "up_to_date")

    def test_failed_backup_stops_before_any_change(self):
        self.legacy_db(stamp="0003_payroll_month_locks")
        import app.modules.platform.safe_upgrade as mod
        orig = mod.create_backup_file
        mod.create_backup_file = lambda: (_ for _ in ()).throw(OSError("disk full"))
        try:
            lines, out = messages()
            self.assertEqual(su.run(out=out), 1)
        finally:
            mod.create_backup_file = orig
        self.assertIn("backup failed", " ".join(lines))
        self.assertFalse(self.has_index())
        self.assertEqual(su.migration_state()["current"], "0003_payroll_month_locks")


if __name__ == "__main__":
    unittest.main()


class LockConflictTests(unittest.TestCase):
    """A live pharmacy writing during the upgrade must not turn the update into a deadlock.

    Measured on a 285 MB database: 0012_money_numeric_rest holds ACCESS EXCLUSIVE on sales/sale_items for 73s, and a
    sale landing at that moment deadlocked the migration (40P01) and aborted the whole upgrade. The run now sets a
    lock_timeout and retries, and this is the classification it retries on.
    """

    class FakePgError(Exception):
        def __init__(self, sqlstate=None, message="boom"):
            super().__init__(message)
            self.sqlstate = sqlstate

    def err(self, sqlstate=None, message="boom"):
        from sqlalchemy.exc import OperationalError

        return OperationalError("ALTER TABLE sales ...", {}, self.FakePgError(sqlstate, message))

    def test_lock_timeout_and_deadlock_are_retryable(self):
        for state in ("55P03", "40P01"):
            self.assertTrue(su._is_lock_conflict(self.err(state)), state)
        self.assertTrue(su._is_lock_conflict(self.err(None, "canceling statement due to lock timeout")))
        self.assertTrue(su._is_lock_conflict(self.err(None, "deadlock detected")))

    def test_a_real_data_error_is_not_retried(self):
        self.assertFalse(su._is_lock_conflict(self.err("23505", "duplicate key value violates unique constraint")))
        self.assertFalse(su._is_lock_conflict(RuntimeError("Refusing to drop the VAT treatment columns")))

    def test_a_lock_conflict_is_retried_and_the_second_try_commits(self):
        """The retry itself: one deadlock, then the same upgrade runs again and commits."""
        from unittest import mock

        from alembic.config import Config

        class FakeConn:
            def __init__(self):
                self.sql = []
                self.committed = False

            def exec_driver_sql(self, statement):
                self.sql.append(statement)

            def commit(self):
                self.committed = True

            def rollback(self):
                pass

            def close(self):
                pass

        conn = FakeConn()
        conns = []

        def connect():
            fresh = FakeConn()
            conns.append(fresh)
            return fresh

        calls = []

        def flaky(cfg, revision):
            calls.append(revision)
            if len(calls) == 1:
                raise self.err("40P01", "deadlock detected")

        cfg = Config()
        with mock.patch.object(su._dbm, "engine", mock.Mock(connect=connect)), \
                mock.patch.object(su.command, "upgrade", flaky), \
                mock.patch.object(su.time, "sleep", lambda s: None):
            lines = []
            su._upgrade_postgres(cfg, out=lines.append)

        self.assertEqual(calls, ["head", "head"])
        self.assertEqual(len(conns), 2)
        self.assertTrue(conns[1].committed)
        self.assertTrue(any("lock_timeout" in s for s in conns[0].sql))
        self.assertTrue(any("Attempt 1 of 3" in line for line in lines), lines)
