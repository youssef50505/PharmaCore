"""Delivery money edges: rounding, over-collection, retries and customer points.

Probes the delivery cash flow (#333/#335/#337) at the boundaries the first suite does not touch.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_edges_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dedges.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, DeliveryRemittance, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryMoneyEdgeTests(unittest.TestCase):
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
            drv = User(username="drve", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="drve", phone="01000000098", user_id=drv.id, is_active=True)
            db.add(driver)
            customer = Customer(name_en="Edge payer", name_ar="دافع", phone="01000000054", address="12 Nile St")
            db.add(customer)
            db.commit()
            self.driver_id, self.customer_id = driver.id, customer.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "drv": ("drve", "pw12345678")})
        r = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, r.status_code, r.text)

    def order(self, door=True, customer=True, qty=2):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if door else 100000, "order_type": "delivery",
                "driver_id": self.driver_id, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": qty}]}
        if door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def post(self, sale_id, action, who="admin", **body):
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers=self.h[who], json=body)

    def customer_row(self):
        db = SessionLocal()
        try:
            c = db.query(Customer).filter(Customer.id == self.customer_id).first()
            return float(c.debt_balance or 0), int(c.loyalty_points or 0)
        finally:
            db.close()

    def test_a_sub_cent_handover_is_refused(self):
        sale = self.order()
        self.post(sale["id"], "start")
        self.post(sale["id"], "deliver", collected_amount=float(sale["total_amount"]))
        r = self.post(sale["id"], "remit", amount=0.004)
        self.assertIn(r.status_code, (400, 409, 422), r.text)
        db = SessionLocal()
        try:
            self.assertEqual(0, db.query(DeliveryRemittance).count())
        finally:
            db.close()

    def test_over_collection_at_the_door_is_refused(self):
        sale = self.order()
        self.post(sale["id"], "start")
        r = self.post(sale["id"], "deliver", collected_amount=float(sale["total_amount"]) + 50)
        self.assertEqual(409, r.status_code, r.text)

    def test_a_retried_deliver_with_another_amount_keeps_the_first(self):
        sale = self.order()
        total = float(sale["total_amount"])
        self.post(sale["id"], "start")
        first = self.post(sale["id"], "deliver", collected_amount=total - 5)
        second = self.post(sale["id"], "deliver", collected_amount=total)
        self.assertEqual(200, second.status_code, second.text)
        self.assertAlmostEqual(total - 5, float(second.json()["delivery_unremitted"]), places=2)
        self.assertAlmostEqual(5.0, self.customer_row()[0], places=2)

    def test_collecting_nothing_puts_the_whole_bill_on_the_customer(self):
        sale = self.order()
        total = float(sale["total_amount"])
        self.post(sale["id"], "start")
        r = self.post(sale["id"], "deliver", collected_amount=0)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(total, self.customer_row()[0], places=2)
        self.assertEqual(0.0, float(r.json()["delivery_unremitted"]))

    def test_points_follow_the_cash_handed_over_in_parts(self):
        sale = self.order(qty=4)
        total = float(sale["total_amount"])
        self.post(sale["id"], "start")
        self.post(sale["id"], "deliver", collected_amount=total)
        before = self.customer_row()[1]
        self.post(sale["id"], "remit", amount=round(total / 2, 2))
        self.post(sale["id"], "remit", amount=round(total - round(total / 2, 2), 2))
        gained = self.customer_row()[1] - before
        self.assertEqual(int(total // 20), gained, f"points for {total}")

    def test_a_driver_cannot_take_his_own_cash(self):
        sale = self.order()
        self.post(sale["id"], "start")
        self.post(sale["id"], "deliver", collected_amount=float(sale["total_amount"]))
        r = self.post(sale["id"], "remit", who="drv", amount=1)
        self.assertEqual(403, r.status_code, r.text)

    def test_a_handover_key_reused_with_another_amount_is_refused_and_is_not_a_second_handover(self):
        # A key names one request: the same handover sent again is a replay, and a different amount under that key is
        # another request, refused. The property this test has always protected - one handover, never two - is
        # asserted on the refused call as well: it leaves no row and moves no money.
        sale = self.order()
        total = float(sale["total_amount"])
        self.post(sale["id"], "start")
        self.post(sale["id"], "deliver", collected_amount=total)
        hdr = dict(self.h["admin"], **{"Idempotency-Key": "edge-key-1"})
        a = self.c.post(f"/api/sales/{sale['id']}/delivery/remit", headers=hdr, json={"amount": 5})
        self.assertEqual(200, a.status_code, a.text)
        self.assertAlmostEqual(5.0, float(a.json()["delivery_remitted"]), places=2)

        b = self.c.post(f"/api/sales/{sale['id']}/delivery/remit", headers=hdr, json={"amount": 7})
        self.assertEqual(422, b.status_code, b.text)
        self.assertEqual("idempotency_key_reused", b.json().get("code"))

        db = SessionLocal()
        try:
            rows = db.query(DeliveryRemittance).all()
            self.assertEqual(1, len(rows), "a refused handover writes nothing")
            self.assertAlmostEqual(5.0, float(rows[0].amount), places=2,
                                   msg="the refused 7.00 never reached the handover")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
