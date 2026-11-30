"""The dashboard near-expiry count and cards follow the owner's near_expiry_days setting (not a fixed 60)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashne_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SystemSetting, User  # noqa: E402
from app.modules.analytics.dashboard_service import dashboard_data  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DashNearExpiry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(MedicineBatch).update({"quantity": 0})
            b = db.query(Branch).first()
            for i, days in enumerate((20, 75, 200)):
                m = Medicine(name_en=f"M{i}", name_ar=f"د{i}", barcode=f"DN{i}", purchase_price=1, selling_price=2, min_stock=0)
                db.add(m); db.flush()
                db.add(MedicineBatch(medicine_id=m.id, branch_id=b.id, batch_number=f"B{i}", quantity=5, initial_quantity=5,
                                     purchase_price=1, expiry_date=clock.today() + timedelta(days=days)))
            db.commit()
        finally:
            db.close()

    def _near(self, setting):
        db = SessionLocal()
        try:
            db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").delete()
            if setting is not None:
                db.add(SystemSetting(key="near_expiry_days", value=setting))
            db.commit()
            admin = db.query(User).filter(User.username == "admin").first()
            d = dashboard_data(None, "daily", db, admin)
            return d["kpis"]["near_expiry_batches_count"], len(d["near_expiry_alerts"])
        finally:
            db.close()

    def test_default_60(self):
        self.assertEqual(self._near(None), (1, 1))

    def test_follows_setting(self):
        self.assertEqual(self._near("90"), (2, 2))
        self.assertEqual(self._near("10"), (0, 0))


if __name__ == "__main__":
    unittest.main()
