"""#188 decision lock: a medicine with no batch rows must NOT raise a low-stock alert (a catalog import
of tens of thousands of items would flood the bell), while a medicine that had stock before still
alerts at zero, because batch rows are never hard-deleted and the emptied rows keep it in the scan."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alertnever_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'al.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402


class NeverStockedAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def _reset(self, db):
        db.query(Notification).delete()
        db.query(MedicineBatch).delete()
        db.query(Medicine).delete()
        branch = db.query(Branch).first() or Branch(name_en="B", name_ar="ف", code="B1")
        db.add(branch)
        db.flush()
        return branch

    def _low_stock_note(self, db):
        return db.query(Notification).filter(Notification.category == "low_stock").one_or_none()

    def test_never_stocked_medicine_does_not_alert(self):
        db = SessionLocal()
        try:
            branch = self._reset(db)
            # imported catalog item, never purchased: no batch rows at all, min_stock set
            med = Medicine(name_en="NeverStocked", name_ar="ابد", barcode="NS1", purchase_price=1, selling_price=2,
                           min_stock=3, strips_per_box=1, tablets_per_strip=10)
            db.add(med)
            db.commit()
            scan_alerts(db)
            note = self._low_stock_note(db)
            self.assertTrue(note is None or "NeverStocked" not in note.message_en)
        finally:
            db.close()

    def test_emptied_medicine_still_alerts(self):
        db = SessionLocal()
        try:
            branch = self._reset(db)
            med = Medicine(name_en="HadStock", name_ar="كان", barcode="NS2", purchase_price=1, selling_price=2,
                           min_stock=3, strips_per_box=1, tablets_per_strip=10)
            db.add(med)
            db.flush()
            # the batch it was once stocked with, now fully sold: the row stays, quantity 0
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="H1", quantity=0, loose_units=0,
                                 initial_quantity=10, purchase_price=1, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            scan_alerts(db)
            note = self._low_stock_note(db)
            self.assertIsNotNone(note)
            self.assertIn("HadStock", note.message_en)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
