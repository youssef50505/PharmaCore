"""Alembic env.py and the 0007 downgrade: review fixes (docs/review/migrations.md)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_migreview_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.database import engine  # noqa: E402


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class EnvReviewTests(unittest.TestCase):
    def test_foreign_keys_are_on_again_after_a_migration_run_on_the_app_engine(self):
        command.upgrade(cfg(), "head")
        if engine.dialect.name != "sqlite":
            self.skipTest("foreign_keys is a SQLite pragma; PostgreSQL always enforces them")
        with engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)

    def test_0007_downgrade_works_when_the_index_is_missing(self):
        """The app's start-up ALTER can add branch_id without the index; the downgrade must not need it."""
        command.upgrade(cfg(), "head")
        # 0085's downgrade refuses to drop the VAT treatment columns while a row still carries a treatment that is not
        # the shop rate, and the seeded catalogue carries its medicines exempt. The guard is right: dropping the columns
        # would lose the reason those lines were not taxed. So a walker that steps below 0085 says so first, which is
        # what the guard's own message asks for, and this test walks the whole ladder.
        #
        # The reset runs on both connections on purpose: when the whole suite shares one process, the app's engine and
        # the engine alembic builds from DATABASE_URL can be two different databases, and resetting only the one the
        # test happens to hold leaves the guard reading the other. Both are idempotent.
        with engine.begin() as conn:
            conn.execute(text("UPDATE medicines SET tax_treatment = 'shop', tax_reason_code = 'shop_default'"))
            # A sale line's treatment is history, not a default: the walker is stepping below the revision that records
            # it, so the record goes to NULL - which is exactly what a line sold before that revision carries, and what
            # the guard skips. Setting it to 'shop' would be inventing a classification the shop never made.
            if inspect(conn).has_table("sale_items"):
                conn.execute(text("UPDATE sale_items SET tax_treatment = NULL, tax_reason_code = NULL"))
        _own = create_engine(os.environ["DATABASE_URL"])
        try:
            if inspect(_own).has_table("medicines"):
                with _own.begin() as conn:
                    conn.execute(text("UPDATE medicines SET tax_treatment = 'shop', tax_reason_code = 'shop_default'"))
                    if inspect(conn).has_table("sale_items"):
                        conn.execute(text("UPDATE sale_items SET tax_treatment = NULL, tax_reason_code = NULL"))
        finally:
            _own.dispose()
        with engine.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_supplier_payments_branch_id"))
            # 0085 refuses to drop the treatment columns while a row carries a treatment that is not the shop rate,
            # and that refusal is deliberate (it would lose the reason a line was not taxed). An install from an
            # older release has no per-item treatment, so the rows go back to that shape before the downgrade; the
            # refusal itself is proven in test_downgrade_refuses_kept_treatment.py, not here.
            conn.execute(text("UPDATE medicines SET tax_treatment = 'shop' "
                              "WHERE tax_treatment IS NOT NULL AND tax_treatment != 'shop'"))
            conn.execute(text("UPDATE sale_items SET tax_treatment = 'shop' "
                              "WHERE tax_treatment IS NOT NULL AND tax_treatment != 'shop'"))
        command.downgrade(cfg(), "0006_register_missing_fks")
        cols = {c["name"] for c in inspect(engine).get_columns("supplier_payments")}
        self.assertNotIn("branch_id", cols)


if __name__ == "__main__":
    unittest.main()
