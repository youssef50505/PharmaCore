"""The expired export follows the near_expiry_days setting, like the expiry-by-branch screen (it used a fixed 60 days). Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expwin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ew.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, SystemSetting  # noqa: E402
from app.modules.analytics.report_export import near_expiry_days  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpiredExportWindowTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset() if hasattr(export_guard, "reset") else None

    def _set_window(self, days):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
            if row is None:
                db.add(SystemSetting(key="near_expiry_days", value=str(days)))
            else:
                row.value = str(days)
            db.commit()
        finally:
            db.close()

    def _batch_in(self, days):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            b.expiry_date = clock.today() + timedelta(days=days)
            db.commit()
            return b.batch_number
        finally:
            db.close()

    def _expired_rows(self):
        r = self.c.get("/api/reports/export?report_type=expired&fmt=xlsx&lang=en", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return [[str(x) for x in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)]

    def test_a_batch_beyond_60_days_is_listed_when_the_setting_is_longer(self):
        batch = self._batch_in(90)
        self._set_window(60)
        self.assertFalse(any(batch in " ".join(r) for r in self._expired_rows()), "90 days out must not be listed with a 60 day window")
        self._set_window(120)
        self.assertTrue(any(batch in " ".join(r) for r in self._expired_rows()), "90 days out must be listed with a 120 day window")

    def test_a_batch_inside_60_days_is_dropped_when_the_setting_is_shorter(self):
        batch = self._batch_in(45)
        self._set_window(30)
        self.assertFalse(any(batch in " ".join(r) for r in self._expired_rows()), "45 days out must not be listed with a 30 day window")

    def test_unreadable_setting_falls_back_to_60(self):
        self._set_window("abc")
        db = SessionLocal()
        try:
            self.assertEqual(near_expiry_days(db), 60)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
