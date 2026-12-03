"""A delivery paid at the register has nothing to collect at the door.

The deliver step only guards `collected_amount` when the order is pay-at-the-door. On an order already
paid at the till a collected amount was accepted and stored on the sale, which left the order on the
delivery queue for good: the queue keeps any delivered order whose collected amount is above what was
remitted, and the remittance step refuses the order because no cash is due. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_paid_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dpaid.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryPaidOrderCollectedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            self.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            drv = User(username="drvp", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="drvp", phone="01000000098", user_id=drv.id, is_active=True)
            db.add(driver)
            db.commit()
            self.driver_id = driver.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def paid_order(self):
        body = {"branch_id": 1, "payment_method": "card", "amount_paid": 100000,
                "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": 2}]}
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def post(self, sale_id, action, **body):
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers=self.h["admin"], json=body)

    def test_a_register_paid_order_stores_no_door_cash_whatever_the_client_sends(self):
        sale = self.paid_order()
        self.assertFalse(sale["cash_at_door"])
        sale_id = sale["id"]
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        delivered = self.post(sale_id, "deliver", collected_amount=100)
        self.assertEqual(200, delivered.status_code, delivered.text)
        row = delivered.json()
        self.assertEqual(0.0, float(row["delivery_collected"] or 0))
        self.assertEqual(0.0, float(row["delivery_unremitted"] or 0))
        self.assertEqual(0, float(row["delivery_events"][-1]["amount"] or 0))
        # the queue keeps a delivered order only while the driver still owes cash, so this one leaves it
        queue = self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"])
        self.assertEqual(200, queue.status_code, queue.text)
        self.assertEqual([], [o["id"] for o in queue.json() if o["id"] == sale_id])

    def test_a_pay_at_the_door_order_still_records_the_collected_amount(self):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True,
                "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": 2}]}
        sale = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, sale.status_code, sale.text)
        sale = sale.json()
        self.assertTrue(sale["cash_at_door"])
        sale_id = sale["id"]
        total = float(sale["total_amount"])
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        delivered = self.post(sale_id, "deliver", collected_amount=total)
        self.assertEqual(200, delivered.status_code, delivered.text)
        self.assertAlmostEqual(total, float(delivered.json()["delivery_collected"]), places=2)
        self.assertAlmostEqual(total, float(delivered.json()["delivery_unremitted"]), places=2)


if __name__ == "__main__":
    unittest.main()
