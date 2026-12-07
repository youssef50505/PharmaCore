"""Alembic: upgrading an empty database builds the same tables as the application, and head is the latest revision."""
import os
import sys
import tempfile
import unittest

import pytest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alembic_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mig.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import Column, ForeignKey, MetaData, Table, create_engine, inspect, text  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class MigrationTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_single_head_is_the_latest_revision(self):
        # not pinned to a name: every new revision would otherwise touch this line
        script = ScriptDirectory.from_config(cfg())
        heads = script.get_heads()
        if len(heads) != 1:
            # A second head is never a typo in one file: it is two revisions sharing one down_revision, and
            # `alembic upgrade head` stops with "multiple heads" while every other test that migrates a private
            # database keeps passing. Name the files, so the fix is a one-line re-point rather than a hunt.
            named = "\n".join(f"  {h}  ->  {script.get_revision(h).path}" for h in heads)
            self.fail(
                f"alembic has {len(heads)} heads, so `upgrade head` is ambiguous. "
                f"Two revisions share a down_revision:\n{named}"
            )

    def test_upgrade_creates_all_application_tables(self):
        # Migrate a private, empty database. The app engine is shared with other test modules when
        # the whole suite runs in one process and already holds data, which is not what this checks.
        own = create_engine(f"sqlite:///{(TMP / 'private_mig.db').as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            have = set(inspect(own).get_table_names())
            want = set(Base.metadata.tables.keys())
            self.assertTrue(want <= have, f"missing tables: {sorted(want - have)}")
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), ScriptDirectory.from_config(cfg()).get_current_head())
            self._check_weekly_off(own)
        finally:
            own.dispose()

    def _check_weekly_off(self, engine):
        # 0002 widened users.weekly_off: the whole seven-day comma list must fit
        weekly_off_len = inspect(engine).get_columns("users")
        weekly_off_len = [c for c in weekly_off_len if c["name"] == "weekly_off"][0]["type"].length
        self.assertGreaterEqual(weekly_off_len, 120)


if __name__ == "__main__":
    unittest.main()


class Migration0005Tests(unittest.TestCase):
    def _db(self, name):
        return create_engine(f"sqlite:///{(TMP / name).as_posix()}")

    def test_aborts_on_duplicate_bonuses_and_changes_nothing(self):
        own = self._db("dup_bonus.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0004_one_open_shift_rota_guard")
                conn.execute(text("DROP INDEX uq_payroll_bonus_user_month"))
                conn.execute(text("DROP TABLE idempotency_keys"))
                conn.execute(text("INSERT INTO users (id, username, full_name_en, full_name_ar, password_hash, role, token_version) VALUES (1,'u','U','U','x','admin',0)"))
                for _ in range(2):
                    conn.execute(text("INSERT INTO payroll_bonuses (user_id, month, amount, note) VALUES (1,'2026-10',100,'')"))
            with self.assertRaises(Exception) as cm:
                with own.begin() as conn:
                    c.attributes["connection"] = conn
                    command.upgrade(c, "head")
            self.assertIn("duplicate rows", str(cm.exception))
            self.assertIn("user 1 month 2026-10", str(cm.exception))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM payroll_bonuses")).scalar(), 2)
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), "0004_one_open_shift_rota_guard")
            self.assertNotIn("idempotency_keys", inspect(own).get_table_names())
        finally:
            own.dispose()

    def test_upgrade_then_downgrade_keeps_data(self):
        own = self._db("roundtrip.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0004_one_open_shift_rota_guard")
                conn.execute(text("DROP INDEX uq_payroll_bonus_user_month"))
                conn.execute(text("DROP TABLE idempotency_keys"))
                conn.execute(text("INSERT INTO users (id, username, full_name_en, full_name_ar, password_hash, role, token_version) VALUES (1,'u','U','U','x','admin',0)"))
                conn.execute(text("INSERT INTO payroll_bonuses (user_id, month, amount, note) VALUES (1,'2026-10',100,'')"))
                command.upgrade(c, "head")
            names = {i["name"] for i in inspect(own).get_indexes("payroll_bonuses")}
            self.assertIn("uq_payroll_bonus_user_month", names)
            self.assertIn("idempotency_keys", inspect(own).get_table_names())
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.downgrade(c, "0004_one_open_shift_rota_guard")
            self.assertNotIn("idempotency_keys", inspect(own).get_table_names())
            self.assertNotIn("uq_payroll_bonus_user_month", {i["name"] for i in inspect(own).get_indexes("payroll_bonuses")})
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT amount FROM payroll_bonuses")).scalar(), 100)
        finally:
            own.dispose()

    def test_sqlite_value_triggers_guard_rows(self):
        # Existing SQLite files get the value guards as triggers (0028); they must actually refuse bad rows.
        own = create_engine(f"sqlite:///{(TMP / 'trig_mig.db').as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            with own.connect() as conn:
                names = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))}
            self.assertIn("ck_expenses_amount_positive_ins", names)
            self.assertIn("ck_expenses_amount_positive_upd", names)
            with pytest.raises(Exception):
                with own.begin() as conn:
                    conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount) VALUES (1, 'x', 'bad', -5)"))
            with own.connect() as conn:
                ok = conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount) VALUES (1, 'x', 'ok', 5)")).rowcount
            self.assertEqual(ok, 1)
        finally:
            own.dispose()


class Migration0082ReturnRequestSaleTests(unittest.TestCase):
    """The desktop app upgrades the database the shop already runs, and that database was built by `create_all`, whose
    foreign keys carry no name. SQLite rebuilds a whole table to add a column, and it refuses the rebuild while any
    constraint in it is unnamed ("Constraint must have a name"), which stopped the upgrade drill at 0082. The column is
    added with a named constraint so the rebuild can go through."""

    def test_upgrades_a_shop_database_whose_foreign_keys_have_no_name(self):
        own = create_engine(f"sqlite:///{(TMP / 'shop_db.db').as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0081_customer_write_offs")
            # Rebuild the table the way an older release's create_all left it: no sale_id, foreign keys unnamed.
            md = MetaData()
            md.reflect(bind=own)
            old = md.tables["return_approval_requests"]
            columns = []
            for col in old.columns:
                if col.name == "sale_id":
                    continue
                fk = list(col.foreign_keys)
                target = ForeignKey(fk[0].target_fullname, ondelete=fk[0].ondelete) if fk else None
                columns.append(Column(col.name, col.type, target, primary_key=col.primary_key, nullable=col.nullable))
            md.remove(old)
            rebuilt = Table("return_approval_requests", md, *columns)
            with own.begin() as conn:
                conn.execute(text("DROP TABLE return_approval_requests"))
            rebuilt.create(bind=own)
            self.assertTrue(rebuilt.foreign_keys, "the table must keep its foreign keys for this to test anything")
            self.assertEqual({fk.name for fk in rebuilt.foreign_keys}, {None})
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertIn("sale_id", {col["name"] for col in inspect(own).get_columns("return_approval_requests")})
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), ScriptDirectory.from_config(cfg()).get_current_head())
        finally:
            own.dispose()
