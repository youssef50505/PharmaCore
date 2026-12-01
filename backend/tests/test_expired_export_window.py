"""Reports: the expired / near-expiry export uses the owner's near_expiry_days setting, like the
expiry-by-branch report (it used a hard-coded 60 days, so the two reports disagreed once the owner changed the window)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expwin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ew.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import MedicineBatch, SystemSetting, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, build_sheet  # noqa: E402
from app.modules.analytics.reports_service import expiry_by_branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpiredExportWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _set_days(self, db, days):
        row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
        row.value = str(days)
        db.commit()

    def _export_batches(self, db, admin):
        rows = build_sheet("expired", ExportRequest(db=db, user=admin, ar=False, branch_id=None, month=None, date_from=None, date_to=None)).rows
        return len(rows)

    def test_export_follows_the_setting_and_ties_to_expiry_by_branch(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            for days in (30, 60, 120):
                self._set_days(db, days)
                cutoff = clock.today() + timedelta(days=days)
                expected = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= cutoff).count()
                self.assertEqual(self._export_batches(db, admin), expected, f"window {days}")
                rep = expiry_by_branch(db, admin)
                self.assertEqual(rep["near_expiry_days"], days)
                self.assertEqual(sum(b["expired_batches"] + b["near_batches"] for b in rep["branches"]), expected, f"window {days}")


if __name__ == "__main__":
    unittest.main()
