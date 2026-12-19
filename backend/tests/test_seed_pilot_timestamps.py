"""scripts/seed_pilot.py must not date anything after the moment it ran.

A seeded row stamped later than the seed itself reads as something that happened after events posted after it:
the stock lane hit a seeded sale stamped 15:35 while the clock said 12:32, and it showed up as a row appearing
after a medicine was flagged controlled. Demo data has to be in the past. This runs the script the way a person
would, as a subprocess, and checks every timestamp column it writes against the wall clock taken once it finished.
"""
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "seed_pilot.py"

# every timestamp the seed writes today; a column that moves is skipped rather than failing on its name
STAMPED = [
    ("sales", "created_at"),
    ("sale_returns", "created_at"),
    ("customer_payments", "created_at"),
    ("purchase_orders", "created_at"),
    ("purchase_orders", "approved_at"),
    ("purchase_orders", "received_date"),
    ("customers", "created_at"),
    ("suppliers", "created_at"),
    ("medicine_batches", "created_at"),
]


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    text = str(value)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.fromisoformat(text[:19])


class SeedPilotTimestampTests(unittest.TestCase):
    def test_nothing_the_seed_writes_is_dated_after_it_ran(self):
        with tempfile.TemporaryDirectory(prefix="pilot_stamp_") as tmp:
            url = f"sqlite:///{Path(tmp, 'pilot.db').as_posix()}"
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "--database", url, "--customers", "6", "--medicines", "20",
                 "--sales", "40", "--suppliers", "3", "--purchase-orders", "8", "--months", "3"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            # The database stores wall-clock time in the pharmacy's timezone (app.core.clock), not the host's. The seed
            # runs in a subprocess, which does not see conftest's frozen test clock, so the upper bound has to be the
            # same real pharmacy wall clock the subprocess wrote with - not support.app_now(), which is frozen to the
            # middle of the month inside pytest (#2764).
            from app.core import clock as app_clock
            finished = datetime.now(app_clock.APP_TZ).replace(tzinfo=None)

            engine = sa.create_engine(url)
            checked = []
            try:
                with engine.connect() as c:
                    for table, column in STAMPED:
                        columns = {col["name"] for col in sa.inspect(engine).get_columns(table)}
                        if column not in columns:
                            continue
                        latest = c.execute(sa.text(f"SELECT max({column}) FROM {table}")).scalar()
                        if latest is None:
                            continue
                        latest_at = _as_datetime(latest)
                        self.assertLessEqual(
                            latest_at, finished,
                            f"{table}.{column} is stamped {latest_at}, after the seed finished at {finished}")
                        checked.append(f"{table}.{column}")
                    # the run has to have written the rows that used to be future-dated, or this proves nothing
                    for table in ("sales", "sale_returns", "customer_payments"):
                        n = c.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar()
                        self.assertGreater(n, 0, f"the seed wrote no {table}: the check would be empty")
            finally:
                engine.dispose()
            self.assertGreaterEqual(len(checked), 6, f"only checked {checked}")


if __name__ == "__main__":
    unittest.main()
