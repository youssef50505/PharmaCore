"""The is_near_expiry flag on a serialized medicine follows the owner's near_expiry_days setting."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_nearexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ne.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.shared.services import serialize_medicine  # noqa: E402


class NearExpirySettingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def _fresh(self, days_setting, expiry_in):
        db = SessionLocal()
        try:
            db.query(MedicineBatch).delete()
            db.query(Medicine).delete()
            db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").delete()
            branch = db.query(Branch).first() or Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            if days_setting is not None:
                db.add(SystemSetting(key="near_expiry_days", value=days_setting))
            med = Medicine(name_en="X", name_ar="س", barcode="NE1", purchase_price=1, selling_price=2)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="N1", quantity=5, initial_quantity=5,
                                 purchase_price=1, expiry_date=clock.today() + timedelta(days=expiry_in)))
            db.commit()
            return serialize_medicine(med)["is_near_expiry"]
        finally:
            db.close()

    def test_default_is_60_days(self):
        self.assertTrue(self._fresh(None, 45))
        self.assertFalse(self._fresh(None, 90))

    def test_setting_is_followed(self):
        self.assertFalse(self._fresh("30", 45))
        self.assertTrue(self._fresh("120", 90))

    def test_bad_setting_falls_back_to_default(self):
        self.assertTrue(self._fresh("abc", 45))
        self.assertTrue(self._fresh("inf", 45))


if __name__ == "__main__":
    unittest.main()
