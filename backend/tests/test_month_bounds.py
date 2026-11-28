"""Every endpoint that takes ?month= answers 400 for a year it cannot compute, instead of a 500."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_month_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'month.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PATHS = ["/api/leaves", "/api/rota/compare", "/api/attendance/daily", "/api/attendance/me", "/api/attendance/report",
         "/api/reports/profit-loss", "/api/reports/profit-loss/export"]


class MonthBoundsTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_absurd_years_are_400_and_normal_months_work(self):
        for path in PATHS:
            for bad in ("0000-05", "9999-12", "1500-01"):
                r = self.c.get(f"{path}?month={bad}", headers=self.h)
                self.assertEqual(r.status_code, 400, (path, bad, r.status_code))
            r = self.c.get(f"{path}?month=2026-10", headers=self.h)
            self.assertEqual(r.status_code, 200, (path, r.status_code, r.text[:200]))


if __name__ == "__main__":
    unittest.main()
