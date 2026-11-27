"""Branch comparison report: totals add up, shares sum to 100, owner only. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchcmp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class BranchComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def q(self, role="admin", extra=""):
        t = clock.today()
        return self.c.get(f"/api/reports/branch-comparison?date_from={t - timedelta(days=29)}&date_to={t}{extra}", headers=self.h[role])

    def test_totals_match_analytics_and_shares_add_up(self):
        d = self.q().json()
        self.assertGreaterEqual(len(d["branches"]), 2)
        self.assertAlmostEqual(sum(b["total_sales"] for b in d["branches"]), d["totals"]["total_sales"], places=2)
        self.assertEqual(sum(b["invoices"] for b in d["branches"]), self.c.get(
            f"/api/reports/analytics?date_from={d['period']['date_from']}&date_to={d['period']['date_to']}", headers=self.h["admin"]).json()["summary"]["total_transactions"])
        if d["totals"]["total_sales"]:
            self.assertAlmostEqual(sum(b["share_pct"] for b in d["branches"]), 100.0, delta=0.3)
        self.assertEqual([b["total_sales"] for b in d["branches"]], sorted((b["total_sales"] for b in d["branches"]), reverse=True))
        self.assertIn("total_profit", d["totals"])

    def test_empty_period_and_bad_range(self):
        d = self.c.get("/api/reports/branch-comparison?date_from=2000-01-01&date_to=2000-01-31", headers=self.h["admin"]).json()
        self.assertTrue(all(b["total_sales"] == 0 and b["sales_change_pct"] is None and b["share_pct"] == 0 for b in d["branches"]))
        self.assertEqual(self.c.get("/api/reports/branch-comparison?date_from=2026-02-01&date_to=2026-01-01", headers=self.h["admin"]).status_code, 400)

    def test_owner_only(self):
        for role in ("pharmacist", "cashier"):
            self.assertEqual(self.q(role).status_code, 403, role)


if __name__ == "__main__":
    unittest.main()
