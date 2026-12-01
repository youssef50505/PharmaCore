"""Report date parameters at the edges: out-of-range years answer a clear 400 (never 500), the boundary years and
single-day / future / empty ranges still work. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_date_edges_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
os.environ["PHARMACORE_EXPORT_BURST"] = "1000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

JSON_ENDPOINTS = ("/api/reports/analytics", "/api/reports/branch-comparison", "/api/reports/employee-sales")
EXPORT_TYPES = ("sales", "purchases")  # the export types that read date_from/date_to


class ReportDateEdgeTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, url, lang=None):
        h = dict(self.h)
        if lang:
            h["Accept-Language"] = lang
        return self.c.get(url, headers=h)

    def test_extreme_years_are_a_400_not_a_500(self):
        for ep in JSON_ENDPOINTS:
            for q in ("date_to=9999-12-31", "date_to=0001-01-01", "date_from=0001-01-01&date_to=0001-01-01",
                      "date_from=9999-12-31&date_to=9999-12-31", "date_from=1999-12-31&date_to=2000-01-02"):
                r = self.get(f"{ep}?{q}")
                self.assertEqual(r.status_code, 400, f"{ep}?{q} -> {r.status_code}")
                self.assertEqual(r.json()["code"], "date_range_invalid", f"{ep}?{q}")

    def test_extreme_years_in_exports(self):
        for t in EXPORT_TYPES:
            for q in ("date_to=9999-12-31", "date_from=0001-01-01&date_to=0001-01-02"):
                r = self.get(f"/api/reports/export?report_type={t}&fmt=xlsx&{q}")
                self.assertEqual(r.status_code, 400, f"{t} {q} -> {r.status_code}")
                self.assertEqual(r.json()["code"], "date_range_invalid")

    def test_error_detail_is_arabic(self):
        r = self.get("/api/reports/analytics?date_to=9999-12-31", lang="ar")
        self.assertEqual(r.status_code, 400)
        self.assertIn("2000", r.json()["detail"])
        self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in r.json()["detail"]), r.json()["detail"])

    def test_boundary_years_still_work(self):
        for ep in JSON_ENDPOINTS:
            for q in ("date_from=2000-01-01&date_to=2000-01-01", "date_from=2100-12-30&date_to=2100-12-31"):
                r = self.get(f"{ep}?{q}")
                self.assertEqual(r.status_code, 200, f"{ep}?{q} -> {r.status_code} {r.text[:100]}")

    def test_single_day_future_and_empty_ranges(self):
        a = self.get("/api/reports/analytics?date_from=2090-05-05&date_to=2090-05-05").json()
        self.assertEqual(a["period"]["days"], 1)
        self.assertEqual((a["summary"]["total_sales"], a["summary"]["total_transactions"], a["summary"]["avg_ticket"]), (0.0, 0, 0.0))
        self.assertEqual(len(a["daily"]), 1)
        e = self.get("/api/reports/employee-sales?date_from=2090-05-05&date_to=2090-05-05").json()
        self.assertEqual((e["employees"], e["totals"]["transactions"], e["totals"]["total"]), ([], 0, 0.0))

    def test_reversed_and_too_long_ranges_keep_their_codes(self):
        r = self.get("/api/reports/analytics?date_from=2026-12-10&date_to=2026-12-01")
        self.assertEqual(r.json()["code"], "date_range_invalid")
        r = self.get("/api/reports/analytics?date_from=2020-01-01&date_to=2026-12-01")
        self.assertEqual(r.json()["code"], "date_range_too_long")

    def test_arabic_indic_and_malformed_dates_are_a_422(self):
        for v in ("٢٠٢٦-١٢-٠١", "2026-02-30", "abc", "2026-1-1"):
            r = self.get(f"/api/reports/analytics?date_from={v}")
            self.assertEqual(r.status_code, 422, v)

    def test_unknown_report_type_and_format(self):
        self.assertEqual(self.get("/api/reports/export?report_type=nope").status_code, 422)
        self.assertEqual(self.get("/api/reports/export?report_type=sales&fmt=csv").status_code, 422)


if __name__ == "__main__":
    unittest.main()
