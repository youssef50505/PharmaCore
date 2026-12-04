"""A driver with an order out for delivery cannot be deactivated: the goods and the cash are with him, and an
inactive driver can no longer close his own run (D61)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_driver_out_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'driverout.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Driver, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DriverDeactivateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            busy, free = Driver(name="Driver Busy", phone="01000000001"), Driver(name="Driver Free", phone="01000000002")
            db.add_all([busy, free])
            db.flush()
            db.add(Sale(invoice_number="DRV-1", branch_id=br.id, cashier_id=admin.id, subtotal=100, tax_amount=0, total_amount=100,
                        total_cost=50, status="completed", created_at=clock.now(), order_type="delivery",
                        delivery_status="out_for_delivery", driver_id=busy.id, driver_name=busy.name))
            db.commit()
            cls.busy_id, cls.free_id = busy.id, free.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_driver_with_an_order_out_cannot_be_deactivated(self):
        r = self.c.put(f"/api/drivers/{self.busy_id}", json={"is_active": False}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)
        db = SessionLocal()
        try:
            self.assertTrue(db.get(Driver, self.busy_id).is_active)
        finally:
            db.close()

    def test_driver_without_orders_out_can_be_deactivated(self):
        r = self.c.put(f"/api/drivers/{self.free_id}", json={"is_active": False}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_other_edits_of_the_busy_driver_still_work(self):
        r = self.c.put(f"/api/drivers/{self.busy_id}", json={"phone": "01099999999"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
