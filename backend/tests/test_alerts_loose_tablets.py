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
        # min_stock 2 boxes = 40 tablets, only 7 loose tablets: at or below minimum, and the message says the 7
        # tablets it counted - "(0)" read as out of stock on the surface that reaches a phone (#1342)
        note = self._scan(7)
        self.assertIsNotNone(note)
        self.assertIn("(7 tablets)", note.message_en)

    def test_opened_box_not_low_when_loose_tablets_exceed_minimum(self):
        # min_stock 2 boxes = 40 tablets, 45 loose tablets (two opened boxes + 5): above the minimum
        self.assertIsNone(self._scan(45, min_stock=2))

    def test_expired_loose_tablets_count_in_the_alert_value(self):
        db = SessionLocal()
        try:
            db.query(Notification).delete()
            db.query(MedicineBatch).delete()
            db.query(Medicine).delete()
            branch = db.query(Branch).first() or Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            med = Medicine(name_en="Loosey", name_ar="لوزي", barcode="LT2", purchase_price=100, selling_price=150,
                           min_stock=0, strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.flush()
            # expired loose-only batch: 7 loose of 20 a box at 100 cost = 35.00 EGP at risk
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="L9", quantity=0, loose_units=7,
                                 initial_quantity=5, purchase_price=100, expiry_date=clock.today() - timedelta(days=1)))
            db.commit()
            scan_alerts(db)
            note = db.query(Notification).filter(Notification.category == "expiry", Notification.severity == "critical").one_or_none()
            self.assertIsNotNone(note)
            self.assertIn("1 batches", note.message_en)
            self.assertIn("35.00", note.message_en)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
