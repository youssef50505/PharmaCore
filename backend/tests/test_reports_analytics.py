"""Reports analytics: period filter, previous-period comparison, daily series, profit hiding. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_analytics_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'analytics.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class AnalyticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.tok = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.tok[role] = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path):
        return self.client.get(path, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def test_all_time_is_opt_in_and_has_no_comparison(self):
        d = self.get("admin", "/api/reports/analytics?all_time=true").json()
        self.assertNotIn("previous_period", d)
        self.assertNotIn("daily", d)

    def test_default_window_is_the_last_90_days_and_equals_the_explicit_range(self):
        today = clock.today()
        default = self.get("admin", "/api/reports/analytics").json()
        explicit = self.get("admin", f"/api/reports/analytics?date_from={today - timedelta(days=89)}&date_to={today}").json()
        self.assertEqual(default["period"]["days"], 90)
        self.assertEqual(default, explicit)
        self.assertEqual(self.get("admin", "/api/reports/analytics?all_time=true&date_from=2000-01-01&date_to=2000-01-07").json()["period"]["days"], 7)

    def test_period_totals_match_daily_series_and_comparison(self):
        today = clock.today()
        d = self.get("admin", f"/api/reports/analytics?date_from={today - timedelta(days=13)}&date_to={today}").json()
        self.assertEqual(d["period"]["days"], 14)
        self.assertEqual(len(d["daily"]), 14)
        self.assertAlmostEqual(sum(x["sales"] for x in d["daily"]), d["summary"]["total_sales"], places=2)
        self.assertAlmostEqual(sum(x["profit"] for x in d["daily"]), d["summary"]["total_profit"], places=2)
        self.assertEqual(sum(x["invoices"] for x in d["daily"]), d["summary"]["total_transactions"])
        prev = d["previous_period"]
        self.assertEqual(prev["date_to"], (today - timedelta(days=14)).isoformat())
        self.assertEqual(prev["date_from"], (today - timedelta(days=27)).isoformat())
        db = SessionLocal()
        try:
            lo = datetime.combine(today - timedelta(days=27), datetime.min.time())
            hi = datetime.combine(today - timedelta(days=13), datetime.min.time())
            rows = db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= lo, Sale.created_at < hi).all()
            self.assertEqual(prev["total_transactions"], len(rows))
            self.assertAlmostEqual(prev["total_sales"], round(sum(s.total_amount for s in rows), 2), places=2)
        finally:
            db.close()
        if prev["total_sales"]:
            expected = round((d["summary"]["total_sales"] - prev["total_sales"]) / prev["total_sales"] * 100, 1)
            self.assertAlmostEqual(d["change_pct"]["total_sales"], expected, places=1)
        else:
            self.assertIsNone(d["change_pct"]["total_sales"])

    def test_empty_period_is_zero_not_error(self):
        d = self.get("admin", "/api/reports/analytics?date_from=2000-01-01&date_to=2000-01-07").json()
        self.assertEqual(d["summary"]["total_sales"], 0)
        self.assertEqual(d["summary"]["avg_ticket"], 0)
        self.assertEqual(len(d["daily"]), 7)
        self.assertIsNone(d["change_pct"]["total_sales"])

    def test_bad_range_rejected(self):
        r = self.get("admin", "/api/reports/analytics?date_from=2026-02-02&date_to=2026-01-01")
        self.assertEqual(r.status_code, 400)

    def test_profit_hidden_from_non_owner(self):
        today = clock.today()
        d = self.get("pharmacist", f"/api/reports/analytics?date_from={today - timedelta(days=29)}&date_to={today}").json()
        self.assertNotIn("total_profit", d["summary"])
        self.assertNotIn("total_profit", d["previous_period"])
        self.assertNotIn("total_profit", d["change_pct"])
        self.assertTrue(all("profit" not in x for x in d["daily"]))
        self.assertTrue(all("profit" not in x for x in d["category_breakdown"]))


if __name__ == "__main__":
    unittest.main()
