"""A deactivated branch holds no stock (deactivation refuses while it does), but its emptied batch rows
remain. The alert scan must not keep raising low-stock alerts for a branch that is closed (D56)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alert_inactive_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'alert_inactive.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed only runs with demo data on; conftest sets it for pytest, not for unittest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InactiveBranchAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Notification).delete()
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_closed_branch_gets_no_low_stock_alert(self):
        db = SessionLocal()
        try:
            closed = Branch(name_en="Closed Annex", name_ar="فرع مقفول", code="CLOSED1", is_active=False)
            db.add(closed)
            db.flush()
            med = db.query(Medicine).filter(Medicine.is_active == True).first()  # noqa: E712
            db.add(MedicineBatch(medicine_id=med.id, branch_id=closed.id, batch_number="EMPTY-1", quantity=0,
                                 initial_quantity=10, purchase_price=1, status="active",
                                 expiry_date=clock.today() + timedelta(days=300)))
            db.commit()
            closed_id = closed.id
            scan_alerts(db)
            titles = [n.title_en for n in db.query(Notification).filter(Notification.branch_id == closed_id).all()]
        finally:
            db.close()
        self.assertEqual(titles, [])


if __name__ == "__main__":
    unittest.main()
