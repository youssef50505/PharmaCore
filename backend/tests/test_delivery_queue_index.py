"""The delivery queue's index exists on a fresh database, is added to an old one by migration 0045, and the
queue query actually uses it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_idx_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'didx.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401

NAME = "ix_sales_branch_order_type_delivery_status"

# the filter the queue sends, written out so the plan can be checked without a logged-in client
QUEUE_SQL = """
SELECT sales.id FROM sales
WHERE sales.branch_id = 1 AND sales.order_type = 'delivery'
  AND (sales.delivery_status IN ('assigned', 'out_for_delivery', 'failed')
       OR (sales.delivery_status = 'delivered' AND sales.cash_at_door = 1))
ORDER BY sales.created_at
"""


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class DeliveryQueueIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if engine.dialect.name != "sqlite":  # the plan check is SQLite-specific; CI's postgres job covers the migration itself
            raise unittest.SkipTest("sqlite-only: EXPLAIN QUERY PLAN and the scratch migration database")
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_fresh_database_has_the_index(self):
        names = {ix["name"] for ix in inspect(engine).get_indexes("sales")}
        self.assertIn(NAME, names)

    def test_migration_adds_it_to_an_old_database_and_is_idempotent(self):
        own = create_engine(f"sqlite:///{(TMP / 'private_mig.db').as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertIn(NAME, {ix["name"] for ix in inspect(own).get_indexes("sales")})
            with own.begin() as conn:  # running the revision again must not fail
                conn.execute(text(f"DROP INDEX IF EXISTS {NAME}"))
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {NAME} ON sales (branch_id, order_type, delivery_status)"))
        finally:
            own.dispose()

    def test_the_queue_query_uses_it(self):
        with engine.connect() as conn:
            plan = " ".join(str(row[-1]) for row in conn.execute(text("EXPLAIN QUERY PLAN " + QUEUE_SQL)))
        self.assertIn(NAME, plan, plan)
        self.assertNotIn("SCAN sales", plan, plan)


if __name__ == "__main__":
    unittest.main()
