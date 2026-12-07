"""The refunded_at migration drills on both engines (#2154).

Up to the new revision, back down over rows that exist, up again over an invoice with a REFUND movement behind it and
one refunded with nothing behind it, then down again with that undated refund still in place.

The rollback is proved the way a rollback actually happens: on a database that has the rows, not on a clean one. It
must always succeed - a migration whose downgrade can refuse turns a small deploy problem into a stop - and it must
leave every invoice where it was, because the day a refund happened is not lost with the column: it is rebuilt from
the REFUND movement on the next upgrade, and an invoice with no movement has no day to lose.

Runs on SQLite always, and on PostgreSQL too when PHARMACORE_TEST_PG points at a scratch database.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REVISION = "0090_sale_refunded_at"
PARENT = "0087_sale_return_tax_amount"
REFUND_AT = "2026-11-15 10:00:00.000000"
# The same instant as a clock value: SQLite hands the day back as the stored text, PostgreSQL as a datetime.
REFUND_MOMENT = datetime(2026, 11, 15, 10, 0)
UNDATED_LINE = "refunded invoices with no day to place them on:"


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                          capture_output=True, text=True)


def _seed(url: str) -> None:
    env = {**os.environ, "DATABASE_URL": url, "PHARMACORE_DEMO_DATA": "1"}
    r = subprocess.run([sys.executable, "-c",
                        "from app.core.database import SessionLocal;"
                        "from app.modules.platform.seed import seed_database;"
                        "db = SessionLocal(); seed_database(db); db.close()"],
                       cwd=BACKEND, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(r.stderr[-800:])


def _moment(value):
    """The refund day, whichever shape the engine hands it back in."""
    return None if value is None else datetime.fromisoformat(str(value))


def _copy_sale(conn, invoice_number: str) -> int:
    """A refunded invoice copied from a seeded one, so every NOT NULL column keeps a value the schema accepts."""
    cur = conn.execute("SELECT * FROM sales LIMIT 1")
    names = [d[0] for d in cur.description]
    row = dict(zip(names, cur.fetchone()))
    row.pop("id", None)
    row["invoice_number"] = invoice_number
    row["idempotency_key"] = None
    row["status"] = "refunded"
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    cur = conn.execute(f"INSERT INTO sales ({cols}) VALUES ({marks})", list(row.values()))
    return cur.lastrowid


def _copy_movement(conn, sale_id: int) -> None:
    """A REFUND movement copied from a seeded one, pointing at the invoice it refunds."""
    cur = conn.execute("SELECT * FROM stock_movements LIMIT 1")
    names = [d[0] for d in cur.description]
    row = dict(zip(names, cur.fetchone()))
    row.pop("id", None)
    row["reference_type"], row["reference_id"], row["created_at"] = "REFUND", sale_id, REFUND_AT
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO stock_movements ({cols}) VALUES ({marks})", list(row.values()))


class RefundedAtMigrationDrill(unittest.TestCase):
    def _drill(self, url: str, prepare, dates, has_column, sale_count, undated) -> None:
        r = _alembic(url, "upgrade", REVISION)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        prepare(url)
        # The upgrade counts the whole scratch database, not this drill's rows alone, and another test may have
        # left a refund in it: read the number the upgrade must print from the rows instead of assuming it is one.
        expected = undated(url)

        r = _alembic(url, "upgrade", REVISION)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertIn(f"{UNDATED_LINE} {expected}", r.stdout,
                      "the upgrade must print how many refunds it could not date")
        got = dates(url)
        self.assertEqual(_moment(got["DRILL-DATED"]), REFUND_MOMENT,
                         "the movement's time must be the invoice's refund day")
        self.assertIsNone(got["DRILL-UNDATED"], "an undated refund must stay unknown, never the sale day")

        # the rollback a deploy would run: it has to work with the undated refund still sitting there
        before = sale_count(url)
        r = _alembic(url, "downgrade", PARENT)
        self.assertEqual(r.returncode, 0, f"the rollback refused: {r.stderr[-800:]}")
        self.assertFalse(has_column(url), "the column survived the rollback")
        self.assertEqual(before, sale_count(url), "the rollback dropped invoices")

        # and up again: the date comes back from the movement, the unknown stays unknown
        r = _alembic(url, "upgrade", REVISION)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertIn(f"{UNDATED_LINE} {expected}", r.stdout,
                      "the re-upgrade must rebuild and re-count the undated refunds")
        got = dates(url)
        self.assertEqual(_moment(got["DRILL-DATED"]), REFUND_MOMENT, "the re-upgrade did not rebuild the refund day")
        self.assertIsNone(got["DRILL-UNDATED"])

    def test_sqlite(self):
        path = Path(tempfile.mkdtemp(prefix="pharmacore_migdrill_")) / "drill.db"
        url = f"sqlite:///{path.as_posix()}"

        def prepare(u):
            _seed(u)  # the ORM knows refunded_at, so the seed runs at the new revision and the column drops after
            conn = sqlite3.connect(path)
            conn.execute("UPDATE sales SET refunded_at = NULL")  # a seeded refund is not this drill's subject
            conn.commit()
            conn.close()
            r = _alembic(u, "downgrade", PARENT)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            conn = sqlite3.connect(path)
            _copy_movement(conn, _copy_sale(conn, "DRILL-DATED"))
            _copy_sale(conn, "DRILL-UNDATED")
            conn.commit()
            conn.close()

        def dates(u):
            conn = sqlite3.connect(path)
            got = dict(conn.execute("SELECT invoice_number, refunded_at FROM sales "
                                    "WHERE invoice_number LIKE 'DRILL-%'").fetchall())
            conn.close()
            return got

        def has_column(u):
            conn = sqlite3.connect(path)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(sales)")]
            conn.close()
            return "refunded_at" in cols

        def sale_count(u):
            conn = sqlite3.connect(path)
            n = conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
            conn.close()
            return n

        def undated(u):
            """Refunded invoices with no REFUND movement behind them: the rows the upgrade cannot date."""
            conn = sqlite3.connect(path)
            n = conn.execute(
                "SELECT COUNT(*) FROM sales s WHERE s.status = 'refunded' AND NOT EXISTS ("
                "  SELECT 1 FROM stock_movements m WHERE m.reference_type = 'REFUND' AND m.reference_id = s.id)"
            ).fetchone()[0]
            conn.close()
            return n

        self._drill(url, prepare, dates, has_column, sale_count, undated)

    @unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "PHARMACORE_TEST_PG not set")
    def test_postgres(self):
        url = os.environ["PHARMACORE_TEST_PG"]
        from sqlalchemy import create_engine, inspect, text

        def prepare(u):
            _seed(u)
            eng = create_engine(u)
            with eng.begin() as conn:
                conn.execute(text("UPDATE sales SET refunded_at = NULL"))
            r = _alembic(u, "downgrade", PARENT)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            with eng.begin() as conn:
                sale = dict(conn.execute(text("SELECT * FROM sales LIMIT 1")).mappings().first())
                sale.pop("id", None)
                sale["invoice_number"], sale["idempotency_key"], sale["status"] = "DRILL-DATED", None, "refunded"
                ins = ("INSERT INTO sales (" + ", ".join(sale) + ") VALUES ("
                       + ", ".join(":" + c for c in sale) + ") RETURNING id")
                dated = conn.execute(text(ins), sale).scalar()
                move = dict(conn.execute(text("SELECT * FROM stock_movements LIMIT 1")).mappings().first())
                move.pop("id", None)
                move.update(reference_type="REFUND", reference_id=dated, created_at=REFUND_AT)
                conn.execute(text("INSERT INTO stock_movements (" + ", ".join(move) + ") VALUES ("
                                  + ", ".join(":" + c for c in move) + ")"), move)
                sale["invoice_number"] = "DRILL-UNDATED"
                conn.execute(text(ins), sale)
            eng.dispose()

        def dates(u):
            eng = create_engine(u)
            with eng.begin() as conn:
                got = dict(conn.execute(text("SELECT invoice_number, refunded_at FROM sales "
                                             "WHERE invoice_number LIKE 'DRILL-%'")).fetchall())
            eng.dispose()
            return {k: (str(v) if v is not None else None) for k, v in got.items()}

        def has_column(u):
            eng = create_engine(u)
            cols = {c["name"] for c in inspect(eng).get_columns("sales")}
            eng.dispose()
            return "refunded_at" in cols

        def sale_count(u):
            eng = create_engine(u)
            with eng.begin() as conn:
                n = conn.execute(text("SELECT COUNT(*) FROM sales")).scalar()
            eng.dispose()
            return n

        def undated(u):
            """Refunded invoices with no REFUND movement behind them: the rows the upgrade cannot date."""
            eng = create_engine(u)
            with eng.begin() as conn:
                n = conn.execute(text(
                    "SELECT COUNT(*) FROM sales s WHERE s.status = 'refunded' AND NOT EXISTS ("
                    "  SELECT 1 FROM stock_movements m WHERE m.reference_type = 'REFUND' AND m.reference_id = s.id)"
                )).scalar()
            eng.dispose()
            return n

        self._drill(url, prepare, dates, has_column, sale_count, undated)


if __name__ == "__main__":
    unittest.main()
