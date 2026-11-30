"""A batch with only an opened box left (quantity 0, loose tablets) is still stock for the low-stock alert."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alertloose_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'al.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402


class LooseTabletsAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def _scan(self, loose, min_stock=2):
        db = SessionLocal()
        try:
            db.query(Notification).delete()
            db.query(MedicineBatch).delete()
            db.query(Medicine).delete()
            branch = db.query(Branch).first() or Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            med = Medicine(name_en="Loosey", name_ar="لوزي", barcode="LT1", purchase_price=1, selling_price=2,
                           min_stock=min_stock, strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="L1", quantity=0, loose_units=loose,
                                 initial_quantity=5, purchase_price=1, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            scan_alerts(db)
            return db.query(Notification).filter(Notification.category == "low_stock").one_or_none()
        finally:
            db.close()

    def test_opened_box_is_stock_when_min_stock_is_zero(self):
        self.assertIsNone(self._scan(7, min_stock=0))

    def test_empty_batch_is_low(self):
        self.assertIsNotNone(self._scan(0))

    def test_opened_box_still_low_when_min_stock_above_one_box(self):
        # min_stock 2 boxes, only an opened box (counted as 1): still at or below minimum, listed with (1) not (0)
        note = self._scan(7)
        self.assertIsNotNone(note)
        self.assertIn("(1)", note.message_en)


if __name__ == "__main__":
    unittest.main()
