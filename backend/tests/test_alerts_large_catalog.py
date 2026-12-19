"""The stock and expiry alert scan must not send one bound value per medicine (SQLite limit 32,766)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alerts_big_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'alerts_big.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed only runs with demo data on; conftest sets it for pytest, not for unittest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import insert  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.platform import alerts  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402


class AlertsLargeCatalog(unittest.TestCase):
    def test_scan_with_more_medicines_than_bind_limit(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            branch = db.query(Branch.id).first()[0]
            first = db.query(Medicine.id).order_by(Medicine.id.desc()).first()[0] + 1
        n = 33_000
        with engine.begin() as conn:
            conn.execute(insert(Medicine.__table__), [
                {"name_en": f"Big {i}", "name_ar": f"كبير {i}", "barcode": f"BIG{i:08d}", "min_stock": 5, "is_active": True}
                for i in range(n)])
            conn.execute(insert(MedicineBatch.__table__), [
                {"medicine_id": first + i, "branch_id": branch, "batch_number": f"BB{i}",
                 "expiry_date": clock.today() + timedelta(days=300), "quantity": 2 if i < 7 else 50,
                 "initial_quantity": 50, "purchase_price": 3, "status": "active"} for i in range(n)])
        with SessionLocal() as db:
            alerts._stock_and_expiry(db, get_settings_dict(db), clock.today())
            db.commit()
            msg = db.query(Notification).filter(Notification.category == "low_stock", Notification.branch_id == branch,
                                                      Notification.message_en.like("%medicines at or below minimum stock%")).first()
        self.assertIsNotNone(msg)
        self.assertIn("Big 0 (2 boxes)", msg.message_en)  # the seven low test medicines are listed, in the unit counted


if __name__ == "__main__":
    unittest.main()
