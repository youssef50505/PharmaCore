"""The delivery page asks the driver for the money the ledger expects, not for the invoice's gross total.

A pay-at-the-door order that was part-returned while the goods were still on the way is collected net:
`expected_cash` nets the return, and `deliver` refuses a collection above that net with
`delivery_overcollected`. The page had no way to know the net figure, so it printed the gross bill and
pre-filled the "cash collected at the door" box with it: the pharmacist read 200.00 for an order whose
bill was 150.00, and tapping Delivered was refused. The queue now carries `delivery_expected`.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dexpected_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dexpected.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryExpectedCashTests(unittest.TestCase):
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
            drv = User(username="drvx", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="drvx", phone="01000000111", user_id=drv.id, is_active=True)
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000112", address="12 Nile St")
            db.add_all([driver, customer])
            db.commit()
            self.driver_id = driver.id
            self.customer_id = customer.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def order(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "order_type": "delivery",
            "collect_at_door": True, "driver_id": self.driver_id, "customer_id": self.customer_id,
            "customer_address": "12 Nile St", "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def out_for_delivery(self):
        sale = self.order()
        self.assertEqual(200, self.c.post(f"/api/sales/{sale['id']}/delivery/start",
                                          headers=self.h["admin"], json={}).status_code)
        return sale

    def part_returned_then_out_for_delivery(self):
        """A customer sends one of two boxes back while the order is still with the pharmacist."""
        sale = self.order()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["admin"], json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "one back before the door"})
        self.assertEqual(200, r.status_code, r.text)
        refund = float(r.json()["refund_amount"])
        self.assertGreater(refund, 0)
        self.assertEqual(200, self.c.post(f"/api/sales/{sale['id']}/delivery/start",
                                          headers=self.h["admin"], json={}).status_code)
        return sale, refund

    def queue_row(self, sale_id):
        r = self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        for row in r.json():
            if row["id"] == sale_id:
                return row
        self.fail(f"sale {sale_id} is not in the delivery queue")

    def test_a_part_returned_door_order_reports_the_net_bill(self):
        sale, refund = self.part_returned_then_out_for_delivery()
        gross = float(sale["total_amount"])

        row = self.queue_row(sale["id"])
        self.assertIn("delivery_expected", row, "the queue does not say what the driver should collect")
        self.assertAlmostEqual(gross - refund, float(row["delivery_expected"]), places=2)

    def test_the_gross_bill_is_refused_at_the_door_once_part_of_it_is_returned(self):
        sale, refund = self.part_returned_then_out_for_delivery()
        gross = float(sale["total_amount"])

        # the page used to send exactly this: the invoice's gross total, pre-filled in the box
        refused = self.c.post(f"/api/sales/{sale['id']}/delivery/deliver", headers=self.h["admin"],
                              json={"collected_amount": gross})
        self.assertEqual(409, refused.status_code, refused.text)
        self.assertIn("delivery_overcollected", refused.text)

        # and the net figure the queue now reports is the one that goes through
        ok = self.c.post(f"/api/sales/{sale['id']}/delivery/deliver", headers=self.h["admin"],
                         json={"collected_amount": gross - refund})
        self.assertEqual(200, ok.status_code, ok.text)
        self.assertAlmostEqual(gross - refund, float(ok.json()["delivery_collected"]), places=2)

    def test_an_order_paid_at_the_till_expects_nothing_at_the_door(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "order_type": "delivery",
            "driver_id": self.driver_id, "customer_id": self.customer_id,
            "customer_address": "12 Nile St", "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        sale = r.json()
        self.assertEqual(200, self.c.post(f"/api/sales/{sale['id']}/delivery/start",
                                          headers=self.h["admin"], json={}).status_code)
        row = self.queue_row(sale["id"])
        self.assertIn("delivery_expected", row)
        self.assertEqual(0.0, float(row["delivery_expected"]))


if __name__ == "__main__":
    unittest.main()
