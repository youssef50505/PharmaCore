"""Expiry checks use the pharmacy's clock (app.core.clock.today), not the server's clock.today().
On a UTC server the two differ for two hours after Cairo midnight."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_clk_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'clk.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock
from app.shared import services  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpiryUsesAppClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_fefo_skips_batches_expired_on_the_app_date(self):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.status == "active", MedicineBatch.quantity > 0).first()
            med = db.get(type(b.medicine), b.medicine_id)
            same = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == b.medicine_id, MedicineBatch.branch_id == b.branch_id)
            expiry = clock.today() + timedelta(days=3)
            for x in same.all():
                x.expiry_date, x.status, x.quantity, x.loose_units = expiry, "active", 5, 0
            db.flush()
            self.assertTrue(services.allocate_fefo_batches(db, b.medicine_id, b.branch_id, 1))
            self.assertTrue(services.allocate_fefo_tablets(db, med, b.branch_id, 1))
            # the pharmacy's date reaches the expiry date: nothing may be allocated any more
            with mock.patch.object(clock, "today", return_value=expiry):
                with self.assertRaises(ValueError):
                    services.allocate_fefo_batches(db, b.medicine_id, b.branch_id, 1)
                with self.assertRaises(ValueError):
                    services.allocate_fefo_tablets(db, med, b.branch_id, 1)
            db.rollback()
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
