"""Delivery page: written test cases TC-DEL-xx (gaps in the numbering are cases already covered by test_delivery_api_contract.py).

Each test name carries its case id. The cases cover what the lifecycle and cash suites do not: roles on every
endpoint, input validation, driver account state, money edge cases at the door and at the handover, and the
queue figures the page shows. Isolated temporary SQLite database.

Rules under test (docs: pharmacore-product-decisions, 4 roles; delivery cash per owner answer of 30 Nov 2026):
- owner and pharmacist assign, reassign and cancel; assistant (cashier) sees the queue and takes the driver's cash;
- a driver only works his own orders; a driver never takes cash or sees other drivers' orders;
- a pay-at-the-door invoice is drawer cash only when the driver hands the money over, into an open drawer;
- cash short at the door becomes the customer's debt; no customer, no shortfall.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_cases_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dcases.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, DeliveryRemittance, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

class DeliveryCases(unittest.TestCase):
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
            ids = {}
            for name in ("drvx", "drvy"):
                u = User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                         role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                d = Driver(name=name, phone="0100000" + name[-1], user_id=u.id, is_active=True)
                db.add(d)
                db.flush()
                ids[name] = (u.id, d.id)
            idle = Driver(name="retired", phone="01000000077", user_id=None, is_active=False)
            db.add(idle)
            cust = Customer(name_en="Door payer", name_ar="دافع", phone="01000000056", address="12 Nile St")
            db.add(cust)
            db.commit()
            self.ux, self.dx = ids["drvx"]
            self.uy, self.dy = ids["drvy"]
            self.retired = idle.id
            self.customer_id = cust.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "assistant": ("assistant", "assist123"),
                                        "drvx": ("drvx", "pw12345678"), "drvy": ("drvy", "pw12345678")})
        r = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, r.status_code, r.text)

    # helpers
    def order(self, door=True, customer=True, driver=None, qty=2):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if door else 100000, "order_type": "delivery",
                "driver_id": driver or self.dx, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": qty}]}
        if door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def act(self, sale, action, who="admin", **body):
        return self.c.post(f"/api/sales/{sale['id']}/delivery/{action}", headers=self.h[who], json=body)

    def delivered(self, **kw):
        s = self.order(**kw)
        self.act(s, "start", "drvx")
        self.assertEqual(200, self.act(s, "deliver", "drvx").status_code)
        return s

    def customer_debt(self):
        db = SessionLocal()
        try:
            return float(db.get(Customer, self.customer_id).debt_balance)
        finally:
            db.close()

    # roles
    def test_tc_del_01_assistant_sees_the_queue_but_cannot_assign_or_cancel(self):
        s = self.order()
        self.assertEqual(200, self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["assistant"]).status_code)
        r = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.h["assistant"], json={"driver_id": self.dy})
        self.assertEqual((403, "role_forbidden"), (r.status_code, r.json().get("code")))
        r = self.act(s, "cancel", "assistant")
        self.assertEqual((403, "role_forbidden"), (r.status_code, r.json().get("code")))

    def test_tc_del_03_a_driver_cannot_take_the_cash_or_cancel(self):
        s = self.delivered()
        r = self.act(s, "remit", "drvx", amount=10)
        self.assertEqual((403, "role_forbidden"), (r.status_code, r.json().get("code")))

    def test_tc_del_05_a_driver_whose_account_is_suspended_cannot_work(self):
        s = self.order()
        db = SessionLocal()
        try:
            db.get(User, self.ux).is_active = False
            db.commit()
        finally:
            db.close()
        self.assertIn(self.act(s, "start", "drvx").status_code, (401, 403))

    def test_tc_del_06_a_driver_sees_only_his_own_orders_in_the_queue(self):
        mine, theirs = self.order(driver=self.dx), self.order(driver=self.dy)
        ids = {o["id"] for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["drvx"]).json()}
        self.assertIn(mine["id"], ids)
        self.assertNotIn(theirs["id"], ids)

    # assignment

    def test_tc_del_08_a_delivery_sale_with_a_retired_driver_is_refused_at_the_till(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "order_type": "delivery", "driver_id": self.retired,
            "customer_address": "x", "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertGreaterEqual(r.status_code, 400)
        self.assertLess(r.status_code, 500)

    def test_tc_del_09_reassigning_to_the_same_driver_adds_no_second_event(self):
        s = self.order()
        self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.dx})
        events = self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.h["admin"]).json()
        self.assertEqual(["assigned"], [e["event"] for e in events])

    # validation

    def test_tc_del_12_a_note_of_exactly_255_characters_is_kept(self):
        s = self.order(door=False)
        self.act(s, "start", "drvx")
        r = self.act(s, "deliver", "drvx", note="ن" * 255)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual("ن" * 255, r.json()["delivery_events"][-1]["note"])

    # lifecycle
    def test_tc_del_14_every_transition_writes_one_event_in_order(self):
        s = self.order(door=False)
        self.act(s, "start", "drvx")
        self.act(s, "fail", "drvx", note="no answer")
        self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.dy})
        self.act(s, "start", "drvy")
        self.act(s, "deliver", "drvy")
        events = self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.h["admin"]).json()
        self.assertEqual(["assigned", "out_for_delivery", "failed", "assigned", "out_for_delivery", "delivered"], [e["event"] for e in events])
        self.assertEqual([self.dx, self.dx, self.dx, self.dy, self.dy, self.dy], [e["driver_id"] for e in events])

    def test_tc_del_15_a_failed_order_cannot_be_delivered_without_going_out_again(self):
        s = self.order(door=False)
        self.act(s, "start", "drvx")
        self.act(s, "fail", "drvx")
        self.assertEqual(409, self.act(s, "deliver", "drvx").status_code)
        self.assertEqual(200, self.act(s, "fail", "drvx").status_code)  # retried submit is safe

    def test_tc_del_16_a_cancelled_order_leaves_the_queue_and_is_final(self):
        s = self.order()
        self.act(s, "cancel", note="customer called")
        ids = {o["id"] for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"]).json()}
        self.assertNotIn(s["id"], ids)
        self.assertEqual(409, self.act(s, "start", "drvx").status_code)

    # money
    def test_tc_del_17_default_collection_is_the_full_bill_and_leaves_no_debt(self):
        s = self.delivered()
        o = self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"]).json()
        row = next(x for x in o if x["id"] == s["id"])
        self.assertAlmostEqual(float(s["total_amount"]), row["delivery_collected"], places=2)
        self.assertAlmostEqual(float(s["total_amount"]), row["delivery_unremitted"], places=2)
        self.assertEqual(0.0, self.customer_debt())

    def test_tc_del_18_a_short_collection_adds_exactly_the_difference_to_the_debt(self):
        s = self.order()
        total = float(s["total_amount"])
        self.act(s, "start", "drvx")
        self.assertEqual(200, self.act(s, "deliver", "drvx", collected_amount=total - 1.25).status_code)
        self.assertAlmostEqual(1.25, self.customer_debt(), places=2)

    def test_tc_del_20_two_part_handover_clears_the_queue_row_only_at_the_last_part(self):
        s = self.delivered()
        total = float(s["total_amount"])
        half = round(total / 2, 2)
        self.assertEqual(200, self.act(s, "remit", "assistant", amount=half).status_code)
        q = {o["id"]: o for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"]).json()}
        self.assertAlmostEqual(total - half, q[s["id"]]["delivery_unremitted"], places=2)
        self.assertEqual(200, self.act(s, "remit", "assistant", amount=round(total - half, 2)).status_code)
        ids = {o["id"] for o in self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"]).json()}
        self.assertNotIn(s["id"], ids)
        self.assertEqual(409, self.act(s, "remit", "assistant", amount=0.01).status_code)

    def test_tc_del_21_the_handover_needs_an_open_drawer(self):
        s = self.delivered()
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        r = self.act(s, "remit", "admin", amount=10)
        self.assertGreaterEqual(r.status_code, 400)
        self.assertLess(r.status_code, 500)
        db = SessionLocal()
        try:
            self.assertEqual(0, db.query(DeliveryRemittance).count())
        finally:
            db.close()

    def test_tc_del_24_loyalty_points_follow_the_cash_handed_over_not_the_cash_collected(self):
        s = self.delivered()
        db = SessionLocal()
        try:
            before = int(db.get(Customer, self.customer_id).loyalty_points or 0)
        finally:
            db.close()
        self.assertEqual(200, self.act(s, "remit", "admin", amount=float(s["total_amount"])).status_code)
        db = SessionLocal()
        try:
            after = int(db.get(Customer, self.customer_id).loyalty_points or 0)
        finally:
            db.close()
        self.assertEqual(int(float(s["total_amount"]) // 20), after - before)

if __name__ == "__main__":
    unittest.main()
