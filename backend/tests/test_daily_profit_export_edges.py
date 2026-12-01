"""Daily profit export on edge ranges: single day, future (empty) day, the longest allowed range, and agreement
with the sales rows of the same window. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dpedges_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Sale, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, build_sheet  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DailyProfitEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, start, end):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            req = ExportRequest(db=db, user=admin, ar=True, branch_id=None, month=None, date_from=start, date_to=end)
            return build_sheet("daily_profit", req)

    def test_future_single_day_is_one_zero_row_and_a_zero_total(self):
        d = clock.today() + timedelta(days=400)
        s = self.sheet(d, d)
        self.assertEqual(len(s.rows), 2)  # the day and the total
        self.assertEqual(s.rows[0][:4], [d.isoformat(), "0", "0.00", "0.00"])
        self.assertEqual(s.rows[-1][1:4], ["0", "0.00", "0.00"])

    def test_longest_allowed_range_has_a_row_per_day_and_totals_match_the_rows(self):
        end = clock.today()
        start = end - timedelta(days=730)
        s = self.sheet(start, end)
        self.assertEqual(len(s.rows), 731 + 1)
        self.assertEqual(sum(int(r[1]) for r in s.rows[:-1]), int(s.rows[-1][1]))
        self.assertEqual(sum(Decimal(r[2]) for r in s.rows[:-1]), Decimal(s.rows[-1][2]))
        with SessionLocal() as db:
            n = db.query(Sale).filter(Sale.status == "completed").count()
        self.assertEqual(int(s.rows[-1][1]), n)


if __name__ == "__main__":
    unittest.main()
