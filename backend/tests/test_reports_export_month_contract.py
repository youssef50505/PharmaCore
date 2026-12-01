"""Report export ?month=: an impossible month is 400 month_invalid for every report type, not a 200 file for
another period. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_repmonth_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'repmonth.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.guards import export_guard  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

TYPES = ["sales", "inventory", "low_stock", "expired", "financial", "suppliers", "purchases", "attendance", "daily_profit",
         "payables_aging", "notifications"]


class ExportMonthContractTests(unittest.TestCase):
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
        cls.h = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_impossible_month_is_400_for_every_type(self):
        for t in TYPES:
            for bad in ("2026-13", "2026-00", "1900-01", "2101-01"):
                with self.subTest(report_type=t, month=bad):
                    export_guard.reset()  # rate-limit memory is process-wide
                    r = self.client.get(f"/api/reports/export?report_type={t}&fmt=xlsx&month={bad}", headers=self.h)
                    self.assertEqual(r.status_code, 400, r.text[:200])
                    self.assertEqual(r.json()["code"], "month_invalid")

    def test_valid_month_still_exports(self):
        for t in ("attendance", "financial"):
            with self.subTest(report_type=t):
                export_guard.reset()
                r = self.client.get(f"/api/reports/export?report_type={t}&fmt=xlsx&month=2026-11", headers=self.h)
                self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
