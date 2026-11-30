"""The monthly chart shows six consecutive calendar months. Stepping back 30 days at a time skipped February
in March and showed December twice."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashm_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dashm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.analytics.dashboard_service import month_starts, sales_chart  # noqa: E402


class MonthBucketTests(unittest.TestCase):
    def test_month_starts_are_consecutive_for_every_month_of_the_year(self):
        for y in (2026, 2027):
            for m in range(1, 13):
                for day in (1, 28, 31 if m in (1, 3, 5, 7, 8, 10, 12) else 28):
                    got = month_starts(date(y, m, day))
                    self.assertEqual(len(got), 6)
                    self.assertEqual(got[-1], date(y, m, 1))
                    idx = [d.year * 12 + d.month for d in got]
                    self.assertEqual(idx, list(range(idx[0], idx[0] + 6)), (y, m, day))

    def test_chart_labels_in_march_include_february_once(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            labels = [r["label"] for r in sales_chart(db.query(Sale), date(2027, 3, 31), "monthly")]
        finally:
            db.close()
            engine.dispose()
        self.assertEqual(labels, ["Oct 2026", "Nov 2026", "Dec 2026", "Jan 2027", "Feb 2027", "Mar 2027"])

    def test_every_bucket_carries_an_iso_start_date_for_localised_axis_labels(self):
        """TC-DASH-AR-01: the UI draws axis labels from `date` in the user's language."""
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            for period, n in (("daily", 14), ("weekly", 6), ("monthly", 6)):
                rows = sales_chart(db.query(Sale), date(2027, 3, 31), period)
                self.assertEqual(len(rows), n)
                for r in rows:
                    date.fromisoformat(r["date"])
            monthly = sales_chart(db.query(Sale), date(2027, 3, 31), "monthly")
            self.assertEqual(monthly[-1]["date"], "2027-03-01")
        finally:
            db.close()
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
