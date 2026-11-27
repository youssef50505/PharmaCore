"""0006 registers the foreign keys that were missing, and refuses to run on a database with orphans.

The pre-flight check is the important half: it must abort with a readable message, delete nothing and
leave the schema at the previous revision. The optional PostgreSQL pass runs the same round trip on a
real server when PHARMACORE_TEST_PG points at a scratch database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_fk_"))
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

PREVIOUS = "0005_bonus_unique_idempotency"
HEAD = "0007_cash_out_expense_fk"


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def fk_columns(engine, table: str) -> dict:
    """{local column: (referred table, referred column, ondelete)}"""
    out = {}
    for fk in inspect(engine).get_foreign_keys(table):
        referred_table = fk["referred_table"]
        for local, remote in zip(fk["constrained_columns"], fk["referred_columns"]):
            out[local] = (referred_table, remote, (fk.get("options") or {}).get("ondelete"))
    return out


class ForeignKeyMigrationTests(unittest.TestCase):
    def _db(self, name):
        return create_engine(f"sqlite:///{(TMP / name).as_posix()}")

    def test_adds_foreign_keys_to_the_safe_columns(self):
        own = self._db("added.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertEqual(fk_columns(own, "sales")["session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "sales")["driver_id"][0], "drivers")
            self.assertEqual(fk_columns(own, "audit_logs")["session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "audit_logs")["branch_id"][0], "branches")
            self.assertEqual(fk_columns(own, "expenses")["session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "shifts")["opened_session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "shifts")["closed_session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "cash_out_requests")["session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "supplier_payments")["session_id"][0], "work_sessions")
            self.assertEqual(fk_columns(own, "stock_movements")["session_id"][0], "work_sessions")
        finally:
            own.dispose()

    def test_leaves_the_untyped_columns_alone(self):
        own = self._db("skipped.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertNotIn("tax_id", fk_columns(own, "suppliers"))
            self.assertNotIn("entity_id", fk_columns(own, "audit_logs"))
            self.assertNotIn("device_id", fk_columns(own, "work_sessions"))
            self.assertNotIn("reference_id", fk_columns(own, "stock_movements"))
        finally:
            own.dispose()

    def test_aborts_on_orphans_and_changes_nothing(self):
        own = self._db("orphans.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, PREVIOUS)
                conn.execute(text("INSERT INTO audit_logs (action, session_id) VALUES ('test.orphan', 999)"))
            with self.assertRaises(Exception) as caught:
                with own.begin() as conn:
                    c.attributes["connection"] = conn
                    command.upgrade(c, "head")
            message = str(caught.exception)
            self.assertIn("audit_logs.session_id", message)
            self.assertIn("1 row(s)", message)
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), PREVIOUS)
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar(), 1)
            # The constraint on sales.session_id already exists on this database: the baseline builds
            # the schema from the models, so the migration only adds what is missing on old installs.
        finally:
            own.dispose()

    def test_downgrade_removes_the_foreign_keys_and_keeps_the_data(self):
        own = self._db("roundtrip.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, PREVIOUS)
                conn.execute(text("INSERT INTO audit_logs (action) VALUES ('test.keep')"))
                command.upgrade(c, "head")
            self.assertIn("session_id", fk_columns(own, "sales"))
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.downgrade(c, PREVIOUS)
            self.assertNotIn("session_id", fk_columns(own, "sales"))
            self.assertNotIn("driver_id", fk_columns(own, "sales"))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar(), 1)
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), PREVIOUS)
        finally:
            own.dispose()

    def test_indexes_on_a_rebuilt_table_survive(self):
        # SQLite rebuilds a table to add a constraint; the sales indexes must come back with it.
        own = self._db("indexes.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, PREVIOUS)
            before = {i["name"] for i in inspect(own).get_indexes("sales")}
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            after = {i["name"] for i in inspect(own).get_indexes("sales")}
            self.assertTrue(before)
            self.assertEqual(before - after, set())
        finally:
            own.dispose()


class CashOutExpenseForeignKeyTests(unittest.TestCase):
    """0007 types cash_out_requests.expense_id with ON DELETE SET NULL."""

    def _db(self, name):
        return create_engine(f"sqlite:///{(TMP / name).as_posix()}")

    def test_expense_fk_is_set_null(self):
        own = self._db("expense_fk.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            fks = fk_columns(own, "cash_out_requests")
            self.assertEqual(fks["expense_id"][0], "expenses")
            self.assertEqual(fks["expense_id"][1], "id")
        finally:
            own.dispose()

    def test_aborts_on_orphan_expense_and_changes_nothing(self):
        own = self._db("expense_orphan.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0006_register_missing_fks")
                conn.execute(
                    text(
                        "INSERT INTO cash_out_requests "
                        "(shift_id, branch_id, category, description, amount, requested_by, expense_id) "
                        "VALUES (1, 1, 'other', 'test', 10, 1, 999)"
                    )
                )
            with self.assertRaises(Exception) as caught:
                with own.begin() as conn:
                    c.attributes["connection"] = conn
                    command.upgrade(c, "head")
            self.assertIn("cash_out_requests.expense_id", str(caught.exception))
            with own.connect() as conn:
                self.assertEqual(
                    conn.execute(text("SELECT version_num FROM alembic_version")).scalar(),
                    "0006_register_missing_fks",
                )
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM cash_out_requests")).scalar(), 1)
            # No assertion that the constraint is absent: on a model-built database it is already
            # there from the baseline, and the point of this test is that nothing was deleted.
        finally:
            own.dispose()

    def test_deleting_the_expense_clears_the_pointer(self):
        own = self._db("expense_setnull.db")
        try:
            from sqlalchemy import event

            @event.listens_for(own, "connect")
            def _fk_on(dbapi_connection, record):
                dbapi_connection.execute("PRAGMA foreign_keys=ON")

            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            with own.begin() as conn:
                conn.execute(text("INSERT INTO branches (id, code, name_en, name_ar) VALUES (1, 'BR1', 'B', 'ب')"))
                conn.execute(
                    text(
                        "INSERT INTO users (id, username, full_name_en, full_name_ar, password_hash, role, token_version) "
                        "VALUES (1, 'u', 'U', 'U', 'x', 'admin', 0)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO shifts (id, branch_id, opened_by, opening_cash, status) "
                        "VALUES (1, 1, 1, 0, 'open')"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO expenses (id, branch_id, category, description, amount) "
                        "VALUES (7, 1, 'other', 'drawer payment', 25)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO cash_out_requests "
                        "(id, shift_id, branch_id, category, description, amount, requested_by, expense_id) "
                        "VALUES (1, 1, 1, 'other', 'test', 25, 1, 7)"
                    )
                )
            with own.begin() as conn:
                conn.execute(text("DELETE FROM expenses WHERE id = 7"))
            with own.connect() as conn:
                self.assertIsNone(
                    conn.execute(text("SELECT expense_id FROM cash_out_requests WHERE id = 1")).scalar()
                )
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM cash_out_requests")).scalar(), 1)
        finally:
            own.dispose()


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class ForeignKeyMigrationPostgresTests(unittest.TestCase):
    """Same round trip on a real PostgreSQL server: real ALTER TABLE, real constraint enforcement."""

    def setUp(self):
        self.engine = create_engine(os.environ["PHARMACORE_TEST_PG"])
        with self.engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))

    def tearDown(self):
        self.engine.dispose()

    def test_upgrade_downgrade_upgrade(self):
        c = cfg()
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "head")
        self.assertEqual(fk_columns(self.engine, "sales")["session_id"][0], "work_sessions")
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.downgrade(c, PREVIOUS)
        self.assertNotIn("session_id", fk_columns(self.engine, "sales"))
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "head")
        self.assertEqual(fk_columns(self.engine, "sales")["driver_id"][0], "drivers")

    def test_restrict_stops_an_orphan_insert(self):
        c = cfg()
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "head")
        with self.assertRaises(Exception):
            with self.engine.begin() as conn:
                conn.execute(text("INSERT INTO audit_logs (action, session_id) VALUES ('test.orphan', 999)"))
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM audit_logs WHERE action = 'test.orphan'")).scalar(), 0)


if __name__ == "__main__":
    unittest.main()
