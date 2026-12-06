"""0080 backfills `phone_key` with the same normaliser the service uses - including Arabic-Indic digits.

The bug this test exists for: a pharmacist types the number on an Arabic keyboard, so the card holds
"٠١٠٠٥٥٥٠١٠١". A backfill that only strips non-digits stores that as the key, while the service normalises the
input to "01005550101" and looks for that - so the same line looks free, and a second card is created for the
same person with no warning. The migration must produce the key the service looks for, whatever shape the
number was written in.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig0080_"))
BACKEND = Path(__file__).resolve().parent.parent
DB = TMP / "phone_key.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

PREVIOUS = "0079_perm_deny_by"
HEAD = "0080_customer_phone_key"

# (name, phone as it was written, the key the service will look for)
LEGACY_CARDS = [
    ("Arabic digits", "٠١٠٠٥٥٥٠١٠١", "01005550101"),
    ("Plus twenty with the trunk zero", "+20 0100 555 0102", "01005550102"),
    ("Double zero, no trunk zero", "0020 100 555 0103", "01005550103"),
    ("Dashes and spaces", "0100-555-0104", "01005550104"),
    ("Arabic digits with a country code", "‎+٢٠ ١٠٠ ٥٥٥ ٠١٠٥", "01005550105"),
]


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class PhoneKeyMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(f"sqlite:///{DB.as_posix()}")
        c = cfg()
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, PREVIOUS)  # the schema as it was before this migration
        # Cards written before the column existed: the key is empty and the number is in whatever shape the
        # pharmacist typed. Inserted as raw rows so no application listener runs on them.
        with cls.engine.begin() as conn:
            for name, phone, _key in LEGACY_CARDS:
                conn.execute(text("INSERT INTO customers (name_en, phone, phone_key, is_active) "
                                  "VALUES (:n, :p, '', 1)"), {"n": name, "p": phone})
            # a card from before the flag existed: is_active is NULL, and the number must still be found
            conn.execute(text("INSERT INTO customers (name_en, phone, phone_key, is_active) "
                              "VALUES ('No flag', '٠١٠٠٥٥٥٠١٠٦', '', NULL)"))
        with cls.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, HEAD)  # the real upgrade(), on a real table, with those rows on it

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def key_of(self, phone):
        with self.engine.begin() as conn:
            row = conn.execute(text("SELECT phone_key FROM customers WHERE phone = :p"), {"p": phone}).fetchone()
        self.assertIsNotNone(row, phone)
        return row[0]

    def test_every_shape_backfills_to_the_key_the_service_looks_for(self):
        for name, phone, expected in LEGACY_CARDS:
            with self.subTest(name=name):
                self.assertEqual(self.key_of(phone), expected)

    def test_the_arabic_digit_card_is_found_and_a_second_card_is_refused(self):
        """The API half runs in its own process: the engine binds once per process, and this file needs it
        bound to the database the migration just ran on, not to the suite's throwaway one."""
        script = r"""
import json, os, sys
from fastapi.testclient import TestClient
from app.core.database import SessionLocal
from app.main import app
from app.modules.platform.seed import seed_database

db = SessionLocal()
try:
    seed_database(db)
finally:
    db.close()
c = TestClient(app)
r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
h = {"Authorization": "Bearer " + r.json()["access_token"]}
out = {}
for name, phone in (("latin_again", "01005550101"), ("plus_twenty_again", "002001005550102"),
                    ("legacy_null_flag", "01005550106"), ("fresh", "01005550999")):
    res = c.post("/api/customers", headers=h, json={"name_en": name, "phone": phone, "address": "Cairo"})
    body = {}
    try:
        body = res.json()
    except Exception:
        body = {}
    out[name] = {"status": res.status_code, "code": body.get("code")}
print(json.dumps(out))
"""
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{DB.as_posix()}", "PHARMACORE_DEMO_DATA": "1"}
        run = subprocess.run([sys.executable, "-c", script], cwd=str(BACKEND), env=env,
                             capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        out = json.loads(run.stdout.strip().splitlines()[-1])
        # The card written in Arabic-Indic digits is found by the Latin spelling of the same line: 409, not 200.
        self.assertEqual(out["latin_again"], {"status": 409, "code": "customer_phone_shared"}, out)
        self.assertEqual(out["plus_twenty_again"], {"status": 409, "code": "customer_phone_shared"}, out)
        # an old row whose is_active is NULL is still a customer on that line
        self.assertEqual(out["legacy_null_flag"], {"status": 409, "code": "customer_phone_shared"}, out)
        # A number that is genuinely new still goes in.
        self.assertEqual(out["fresh"], {"status": 200, "code": None}, out)

    def test_downgrade_puts_the_column_and_the_unique_index_back(self):
        c = cfg()
        scratch = TMP / "down.db"
        eng = create_engine(f"sqlite:///{scratch.as_posix()}")
        try:
            with eng.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, HEAD)
                command.downgrade(c, PREVIOUS)
            with eng.begin() as conn:
                cols = {r[1] for r in conn.execute(text("PRAGMA table_info(customers)"))}
                idx = {r[1]: bool(r[2]) for r in conn.execute(text("PRAGMA index_list(customers)"))}
            self.assertNotIn("phone_key", cols)
            self.assertTrue(idx.get("ix_customers_phone"), idx)
        finally:
            eng.dispose()


if __name__ == "__main__":
    unittest.main()
