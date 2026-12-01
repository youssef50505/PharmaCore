"""Delivery orders: state transitions, roles, retries and the driver-scoped queue."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'delivery.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import DeliveryEvent, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DeliveryLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            users = {}
            for name in ("drv1", "drv2"):
                u = User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                         role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                d = Driver(name=name, phone="0100000" + name[-1], user_id=u.id, is_active=True)
                db.add(d)
                db.flush()
                users[name] = d.id
            db.commit()
            cls.d1, cls.d2 = users["drv1"], users["drv2"]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.drv1 = login(cls.c, "drv1", "pw12345678")
        cls.drv2 = login(cls.c, "drv2", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def order(self, driver=None):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "order_type": "delivery",
            "driver_id": driver or self.d1, "customer_address": "12 Nile St",
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, sale, action, headers=None, **body):
        return self.c.post(f"/api/sales/{sale['id']}/delivery/{action}", headers=headers or self.admin, json=body)

    def test_new_delivery_sale_starts_assigned_with_an_event(self):
        s = self.order()
        self.assertEqual(s["delivery_status"], "assigned")
        ev = self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.admin).json()
        self.assertEqual([e["event"] for e in ev], ["assigned"])

    def test_happy_path_and_retries_are_idempotent(self):
        s = self.order()
        self.assertEqual(self.post(s, "start", self.drv1).json()["delivery_status"], "out_for_delivery")
        self.assertEqual(self.post(s, "start", self.drv1).status_code, 200)  # retry
        r = self.post(s, "deliver", self.drv1, collected_amount=55.5)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["delivery_status"], "delivered")
        self.assertAlmostEqual(r.json()["delivery_collected"], 55.5)
        self.assertEqual(self.post(s, "deliver", self.drv1, collected_amount=99).json()["delivery_collected"], 55.5)
        events = [e["event"] for e in self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.admin).json()]
        self.assertEqual(events, ["assigned", "out_for_delivery", "delivered"])

    def test_no_refund_or_return_while_the_goods_are_with_the_driver(self):
        s = self.order()
        self.post(s, "start", self.drv1)
        refund = self.c.post(f"/api/sales/{s['id']}/refund", headers=self.admin)
        self.assertEqual(409, refund.status_code, refund.text)
        self.assertEqual("delivery_in_progress", refund.json()["code"])
        ret = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.admin,
                          json={"items": [{"sale_item_id": s["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(409, ret.status_code, ret.text)
        self.assertEqual("delivery_in_progress", ret.json()["code"])
        # the driver reports the delivery failed, so the goods are back: the refund goes through
        self.post(s, "fail", self.drv1, note="customer refused")
        self.assertEqual(200, self.c.post(f"/api/sales/{s['id']}/refund", headers=self.admin).status_code)

    def test_cannot_deliver_before_start_or_restart_after_delivery(self):
        s = self.order()
        self.assertEqual(self.post(s, "deliver", self.drv1).status_code, 409)
        self.post(s, "start", self.drv1)
        self.post(s, "deliver", self.drv1)
        self.assertEqual(self.post(s, "start", self.drv1).status_code, 409)
        self.assertEqual(self.post(s, "cancel").status_code, 409)

    def test_failed_then_reassigned_then_cancelled(self):
        s = self.order()
        self.post(s, "start", self.drv1)
        self.assertEqual(self.post(s, "fail", self.drv1, note="no answer").json()["delivery_status"], "failed")
        r = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.admin, json={"driver_id": self.d2})
        self.assertEqual(r.json()["delivery_status"], "assigned")
        self.assertEqual(r.json()["driver_id"], self.d2)
        self.assertEqual(self.post(s, "cancel", note="customer left").json()["delivery_status"], "cancelled")
        self.assertEqual(self.post(s, "cancel").status_code, 200)  # retry
        self.assertEqual(self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.admin, json={"driver_id": self.d1}).status_code, 409)

    def test_a_driver_only_touches_his_own_orders_and_cannot_assign_or_cancel(self):
        s = self.order(self.d1)
        self.assertEqual(self.post(s, "start", self.drv2).status_code, 403)
        self.assertEqual(self.post(s, "cancel", self.drv1).status_code, 403)
        r = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.drv1, json={"driver_id": self.d2})
        self.assertEqual(r.status_code, 403)

    def test_queue_is_scoped_to_the_driver(self):
        s1, s2 = self.order(self.d1), self.order(self.d2)
        q1 = {o["id"] for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.drv1).json()}
        self.assertIn(s1["id"], q1)
        self.assertNotIn(s2["id"], q1)
        qa = {o["id"] for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.admin).json()}
        self.assertTrue({s1["id"], s2["id"]} <= qa)

    def test_pickup_sale_is_not_a_delivery_order(self):
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                                                                 "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.json()["delivery_status"], "")
        self.assertEqual(self.post(r.json(), "start").status_code, 400)

    def test_driver_list_is_closed_to_the_delivery_role(self):
        self.assertEqual(self.c.get("/api/drivers", headers=self.drv1).status_code, 403)
        self.assertEqual(self.c.get("/api/drivers", headers=self.admin).status_code, 200)


if __name__ == "__main__":
    unittest.main()
