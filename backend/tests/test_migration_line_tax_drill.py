"""The VAT treatment migration drills on both engines (#1683).

Upgrade, downgrade, upgrade again, and then the refusal: with a classified row present the downgrade must stop and
name the row, because dropping the columns would lose the reason a line was not taxed. Runs on SQLite always, and on
PostgreSQL too when PHARMACORE_TEST_PG points at a scratch database - so CI proves both engines in one run.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REVISION = "0085_line_tax_treatment"
PARENT = "0084_supplier_credit_note_tax"


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                          capture_output=True, text=True)


def _reset_treatments(url: str) -> None:
    """Start the ladder from the state 0085's guard asks for.

    The guard refuses to drop the treatment columns while a row carries a treatment that is not the shop rate, and
    the PostgreSQL scratch database this drill reuses may already hold the seeded catalogue, whose medicines are
    exempt. The guard is about a real shop's data, not about this walk, so the walk resets first."""
    from sqlalchemy import create_engine, inspect as _inspect, text as _text
    eng = create_engine(url)
    try:
        if "medicines" in _inspect(eng).get_table_names():
            with eng.begin() as conn:
                conn.execute(_text("UPDATE medicines SET tax_treatment = 'shop', tax_reason_code = 'shop_default'"))
                # A sale line's treatment is history: stepping below the revision that records it leaves the line with
                # no treatment, which is what the guard skips. Writing 'shop' there would invent a classification.
                if "sale_items" in _inspect(eng).get_table_names():
                    conn.execute(_text("UPDATE sale_items SET tax_treatment = NULL, tax_reason_code = NULL"))
    finally:
        eng.dispose()


class LineTaxMigrationDrill(unittest.TestCase):
    def _drill(self, url: str, classify) -> None:
        _reset_treatments(url)
        for step in (("upgrade", "head"), ("downgrade", PARENT), ("upgrade", "head")):
            r = _alembic(url, *step)
            self.assertEqual(r.returncode, 0, f"{step}: {r.stderr[-800:]}")
        classify(url)
        r = _alembic(url, "downgrade", PARENT)
        self.assertNotEqual(r.returncode, 0, "the downgrade dropped the columns with a classified row present")
        self.assertIn("Refusing to drop the VAT treatment columns", r.stderr)
        self.assertIn("Panadol Extra", r.stderr, "the refusal must name the row that stopped it")

    def test_sqlite(self):
        path = Path(tempfile.mkdtemp(prefix="pharmacore_migdrill_")) / "drill.db"
        url = f"sqlite:///{path.as_posix()}"

        def classify(u):
            # seed in a child process, so the engine is built from this URL and not from the suite's own database
            env = {**os.environ, "DATABASE_URL": u, "PHARMACORE_DEMO_DATA": "1"}
            r = subprocess.run([sys.executable, "-c",
                                "from app.core.database import SessionLocal;"
                                "from app.modules.platform.seed import seed_database;"
                                "db = SessionLocal(); seed_database(db); db.close()"],
                               cwd=BACKEND, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            conn = sqlite3.connect(path)
            conn.execute("UPDATE medicines SET tax_treatment='exempt', tax_reason_code='vat_exempt_medicine' "
                         "WHERE id = (SELECT min(id) FROM medicines)")
            conn.commit()
            conn.close()

        self._drill(url, classify)

    @unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "PHARMACORE_TEST_PG not set")
    def test_postgres(self):
        url = os.environ["PHARMACORE_TEST_PG"]

        def classify(u):
            """Classify a medicine, seeding the catalogue first when the database is empty.

            This half used to lean on the shard database already holding the seeded catalogue, so the walk was only
            honest when another file had run before it. Run by itself - the tests-alone lane, one file per process,
            one empty database - `UPDATE ... WHERE id = (SELECT min(id) FROM medicines)` matched no row, the guard
            had nothing to refuse, the downgrade went through, and the drill failed on its own assertion (#2680)."""
            from sqlalchemy import create_engine, text
            eng = create_engine(u)
            try:
                with eng.connect() as conn:
                    medicines = conn.execute(text("SELECT count(*) FROM medicines")).scalar()
                if not medicines:
                    env = {**os.environ, "DATABASE_URL": u, "PHARMACORE_DEMO_DATA": "1"}
                    seeded = subprocess.run([sys.executable, "-c",
                                             "from app.core.database import SessionLocal;"
                                             "from app.modules.platform.seed import seed_database;"
                                             "db = SessionLocal(); seed_database(db); db.close()"],
                                            cwd=BACKEND, env=env, capture_output=True, text=True)
                    self.assertEqual(seeded.returncode, 0, seeded.stderr[-800:])
                with eng.begin() as conn:
                    conn.execute(text("UPDATE medicines SET tax_treatment='exempt', "
                                      "tax_reason_code='vat_exempt_medicine' "
                                      "WHERE id = (SELECT min(id) FROM medicines)"))
                    classified = conn.execute(text(
                        "SELECT count(*) FROM medicines WHERE tax_treatment <> 'shop'")).scalar()
                # the walk is only a walk if a row really is classified: without this, an empty database reads as
                # "the downgrade dropped the columns" instead of "nothing was classified" (#2680)
                self.assertGreater(classified, 0, "no medicine was classified, so the walk proved nothing")
            finally:
                eng.dispose()

        self._drill(url, classify)


if __name__ == "__main__":
    unittest.main()
