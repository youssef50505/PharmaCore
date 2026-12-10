"""0098 rewrites a stored `batch_price` policy, and it starts from a row that is really there (#2347).

The retired policy is refused by the API and translated on read, so every screen and every sale behaves as if it were
gone. The row was still in the table, and that is what a rollback reads: an older build would find `batch_price`,
honour it, and charge each lot's own price with nothing on any screen saying the policy came back. The test starts
from a database that has the row - inserted raw, because no API accepts the value any more - and asserts the stored
value after the upgrade, not the value the new code would have translated.

Also pinned: the other settings are untouched, a second run changes nothing, and a database that never had the row
ends up identical.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig0098_"))
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

PREVIOUS = "0097_return_item_condition"
HEAD = "0098_pricing_policy_retired"


def test_revision_id_fits_the_version_table():
    """`alembic_version.version_num` is VARCHAR(32): a longer id passes on SQLite and fails on PostgreSQL.

    That is how a 33-character revision id reached CI and broke every Postgres shard, the compose smoke and the
    migration drill at once, while the SQLite tests were green.
    """
    assert len(HEAD) <= 32, f"{HEAD} is {len(HEAD)} characters, the version column holds 32"


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def stored(engine, key):
    with engine.connect() as con:
        row = con.execute(text("SELECT value FROM system_settings WHERE key = :k"), {"k": key}).first()
    return None if row is None else row[0]


class PricingPolicyMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(f"sqlite:///{(TMP / 'policy.db').as_posix()}")
        c = cfg()
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, PREVIOUS)
        # The row a shop that chose the retired policy really has, written raw: the API refuses the value now.
        with cls.engine.begin() as conn:
            con_rows = [
                ("pricing_policy", "batch_price"),
                ("tax_rate", "14"),
                ("currency", "EGP"),
            ]
            for key, value in con_rows:
                conn.execute(
                    text("INSERT INTO system_settings (key, value) VALUES (:k, :v)"), {"k": key, "v": value}
                )
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, HEAD)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def test_the_stored_retired_policy_is_rewritten(self):
        self.assertEqual("default_price", stored(self.engine, "pricing_policy"),
                         "the row a rollback reads must not carry the retired policy")

    def test_the_other_settings_are_untouched(self):
        self.assertEqual("14", stored(self.engine, "tax_rate"))
        self.assertEqual("EGP", stored(self.engine, "currency"))

    def test_running_it_again_changes_nothing(self):
        c = cfg()
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, HEAD)
            command.upgrade(c, HEAD)
        self.assertEqual("default_price", stored(self.engine, "pricing_policy"))


class PricingPolicyMigrationOnAShopWithoutIt(unittest.TestCase):
    """A database that never stored the retired policy must come out of the upgrade unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(f"sqlite:///{(TMP / 'clean.db').as_posix()}")
        c = cfg()
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, PREVIOUS)
        with cls.engine.begin() as conn:
            conn.execute(text("INSERT INTO system_settings (key, value) VALUES ('tax_rate', '0')"))
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, HEAD)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def test_no_policy_row_is_invented(self):
        self.assertIsNone(stored(self.engine, "pricing_policy"),
                          "a shop that never chose the policy must not be given one")
        self.assertEqual("0", stored(self.engine, "tax_rate"))


if __name__ == "__main__":
    unittest.main()
