"""Report date filters outside the years 2000-2100 answer 400 date_range_invalid with an Arabic message, not a 500. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_datebounds_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'db.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReportDateBoundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _bad(self, url):
        r = self.c.get(url, headers={**self.h, "Accept-Language": "ar"})
        self.assertEqual(r.status_code, 400, f"{url}: {r.text}")
        self.assertEqual(r.json()["code"], "date_range_invalid")
        self.assertIn("2000", r.json()["detail"])
        self.assertRegex(r.json()["detail"], "[\u0600-\u06FF]", "detail must be Arabic for an Arabic client")

    def test_analytics_before_2000(self):
        self._bad("/api/reports/analytics?date_from=0001-01-01&date_to=0001-02-01")

    def test_branch_comparison_after_2100(self):
        self._bad("/api/reports/branch-comparison?date_from=9999-12-01&date_to=9999-12-31")

    def test_employee_sales_year_9999(self):
        self._bad("/api/reports/employee-sales?date_to=9999-12-31")

    def test_exports_with_one_open_end(self):
        self._bad("/api/reports/export?report_type=sales&fmt=xlsx&date_to=9999-12-31")
        self._bad("/api/reports/export?report_type=purchases&fmt=xlsx&date_to=9999-12-31")
        self._bad("/api/reports/export?report_type=financial&fmt=xlsx&date_from=0001-01-01")
        self._bad("/api/reports/export?report_type=daily_profit&fmt=xlsx&date_from=1999-12-31&date_to=2000-01-02")

    def test_normal_ranges_still_work(self):
        for url in ("/api/reports/analytics?date_from=2026-11-01&date_to=2026-11-30",
                    "/api/reports/export?report_type=sales&fmt=xlsx&date_to=2026-12-31"):
            self.assertEqual(self.c.get(url, headers=self.h).status_code, 200, url)


if __name__ == "__main__":
    unittest.main()
