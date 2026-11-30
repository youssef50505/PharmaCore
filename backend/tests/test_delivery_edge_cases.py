"""Delivery orders: edge and negative cases around money validation, roles, branches and retries.

Complements test_delivery_lifecycle.py (state machine, driver scoping) and
test_delivery_cash.py (pay-at-the-door money flow) with the hostile inputs and odd
states a busy pharmacy actually hits: bad amounts, dead drivers, closed drawers,
cross-branch probes and repeated submits. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_edge_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryEdgeCaseTests(unittest.TestCase):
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
            drivers = {}
            for name in ("edrv1", "edrv2", "edrvghost"):
                u = User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                         role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                if name != "edrvghost":  # the ghost login works as a courier but has no driver record
                    d = Driver(name=name, phone="0100000" + name[-1], user_id=u.id, is_active=True)
                    db.add(d)
                    db.flush()
                    drivers[name] = d.id
            inactive_user = User(username="edrvoff", full_name_en="edrvoff", full_name_ar="edrvoff",
                                 password_hash=hash_password("pw12345678"), role="delivery", branch_id=1, is_active=True)
            db.add(inactive_user)
            db.flush()
            inactive = Driver(name="edrvoff", phone="01000000003", user_id=inactive_user.id, is_active=False)
            db.add(inactive)
            db.flush()
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000055", address="12 Nile St")
            db.add(customer)
            db.commit()
            self.d1, self.d2, self.inactive_driver_id = drivers["edrv1"], drivers["edrv2"], inactive.id
            self.customer_id = customer.id
        finally:
            db.close()
        self.h = login_headers(self.c, {
            "admin": ("admin", "admin123"),
            "pharmacist": ("pharmacist", "pharma123"),
            "assistant": ("assistant", "assist123"),
            "drv1": ("edrv1", "pw12345678"),
            "drv2": ("edrv2", "pw12345678"),
            "ghost": ("edrvghost", "pw12345678"),
        })
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)
        self.shift_id = opened.json()["id"]

    # -- helpers -------------------------------------------------------------

    def order(self, customer=False, collect_at_door=True, driver=None):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if collect_at_door else 100000,
                "order_type": "delivery", "driver_id": driver or self.d1, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": 2}]}
        if collect_at_door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def post(self, sale_id, action, headers=None, **body):
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers=headers or self.h["admin"], json=body)

    def out_for_delivery(self, customer=False):
        sale = self.order(customer=customer)
        self.assertEqual(200, self.post(sale["id"], "start").status_code)
        return sale

    def delivered(self, customer=False):
        sale = self.out_for_delivery(customer=customer)
        total = float(sale["total_amount"])
        r = self.post(sale["id"], "deliver", collected_amount=total)
        self.assertEqual(200, r.status_code, r.text)
        return sale, total

    def db(self):
        return SessionLocal()

    # -- amount validation ----------------------------------------------------

    def raw_post(self, sale_id, action, body_text):
        # a hostile client can send JSON literals the standard encoders refuse (NaN, Infinity)
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers={**self.h["admin"], "Content-Type": "application/json"},
                           content=body_text)

    def test_remit_rejects_zero_negative_nan_and_huge_amounts(self):
        sale, total = self.delivered()
        for bad in (0, -50, 1_000_001):
            r = self.post(sale["id"], "remit", amount=bad)
            self.assertEqual(422, r.status_code, f"amount={bad}: {r.text}")
        for literal in ("NaN", "Infinity", "-Infinity"):
            r = self.raw_post(sale["id"], "remit", f'{{"amount": {literal}}}')
            self.assertEqual(422, r.status_code, f"amount={literal}: {r.text}")
        # nothing was recorded for any of them
        self.assertAlmostEqual(0.0, float(self.post(sale["id"], "remit", amount=total).json()["delivery_unremitted"]), places=2)

    def test_deliver_rejects_negative_nan_and_huge_collected_amounts(self):
        sale = self.out_for_delivery(customer=True)
        for bad in (-10, 1_000_001):
            r = self.post(sale["id"], "deliver", collected_amount=bad)
            self.assertEqual(422, r.status_code, f"collected={bad}: {r.text}")
        for literal in ("NaN", "Infinity", "-Infinity"):
            r = self.raw_post(sale["id"], "deliver", f'{{"collected_amount": {literal}}}')
            self.assertEqual(422, r.status_code, f"collected={literal}: {r.text}")
        # the order is still on the road and the customer owes nothing
        q = self.c.get("/api/delivery/queue", headers=self.h["admin"], params={"branch_id": 1}).json()
        self.assertEqual("out_for_delivery", {o["id"]: o for o in q}[sale["id"]]["delivery_status"])
        with self.db() as db:
            self.assertEqual(0, db.get(Customer, self.customer_id).debt_balance or 0)

    def test_notes_longer_than_255_characters_are_rejected(self):
        sale = self.order()
        long_note = "x" * 300
        self.assertEqual(422, self.c.post(f"/api/sales/{sale['id']}/delivery/assign",
                                          headers=self.h["admin"], json={"driver_id": self.d2, "note": long_note}).status_code)
        self.post(sale["id"], "start")
        self.assertEqual(422, self.post(sale["id"], "fail", note=long_note).status_code)
        self.assertEqual(422, self.post(sale["id"], "cancel", note=long_note).status_code)

    # -- drawer and driver state ----------------------------------------------

    def test_remit_needs_an_open_drawer(self):
        sale, total = self.delivered()
        with self.db() as db:
            db.query(Shift).filter(Shift.id == self.shift_id).update({"status": "closed"})
            db.commit()
        r = self.post(sale["id"], "remit", amount=total)
        self.assertEqual(409, r.status_code, r.text)
        self.assertEqual("shift_required", r.json()["code"])

    def test_assign_rejects_unknown_or_inactive_drivers(self):
        sale = self.order()
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": 999999})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("delivery_driver_invalid", r.json()["code"])
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.inactive_driver_id})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("delivery_driver_invalid", r.json()["code"])

    def test_a_deactivated_driver_cannot_move_his_order_but_staff_can_reassign(self):
        sale = self.order()  # assigned to d1
        with self.db() as db:
            db.query(Driver).filter(Driver.id == self.d1).update({"is_active": False})
            db.commit()
        self.assertEqual(403, self.post(sale["id"], "start", self.h["drv1"]).status_code)
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.d2})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(self.d2, r.json()["driver_id"])
        self.assertEqual(200, self.post(sale["id"], "start", self.h["drv2"]).status_code)

    def test_a_delivery_login_without_a_driver_record_gets_an_empty_queue(self):
        self.order()
        r = self.c.get("/api/delivery/queue", headers=self.h["ghost"], params={"branch_id": 1})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual([], r.json())

    # -- roles -----------------------------------------------------------------

    def test_the_assistant_sees_the_queue_but_cannot_move_orders(self):
        sale = self.order()
        r = self.c.get("/api/delivery/queue", headers=self.h["assistant"], params={"branch_id": 1})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIn(sale["id"], {o["id"] for o in r.json()})
        self.assertEqual(403, self.post(sale["id"], "start", self.h["assistant"]).status_code)
        self.assertEqual(403, self.post(sale["id"], "deliver", self.h["assistant"], collected_amount=10).status_code)
        self.assertEqual(403, self.post(sale["id"], "fail", self.h["assistant"], note="x").status_code)
        self.assertEqual(403, self.post(sale["id"], "cancel", self.h["assistant"], note="x").status_code)
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["assistant"], json={"driver_id": self.d2})
        self.assertEqual(403, r.status_code, r.text)

    def test_the_assistant_can_take_the_drivers_cash(self):
        # the assistant is the cashier in the 4-role model: taking the handover is his job
        sale, total = self.delivered()
        r = self.post(sale["id"], "remit", self.h["assistant"], amount=total)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["delivery_unremitted"]), places=2)

    def test_a_driver_cannot_see_another_drivers_unremitted_cash(self):
        sale, total = self.delivered()  # d1 owes the cash
        q2 = {o["id"] for o in self.c.get("/api/delivery/queue", headers=self.h["drv2"], params={"branch_id": 1}).json()}
        self.assertNotIn(sale["id"], q2)
        q1 = {o["id"] for o in self.c.get("/api/delivery/queue", headers=self.h["drv1"], params={"branch_id": 1}).json()}
        self.assertIn(sale["id"], q1)

    # -- branches ----------------------------------------------------------------

    def test_a_pharmacist_cannot_touch_another_branchs_orders(self):
        sale = self.order()
        with self.db() as db:
            db.query(Sale).filter(Sale.id == sale["id"]).update({"branch_id": 2})
            db.commit()
        r = self.c.get("/api/delivery/queue", headers=self.h["pharmacist"], params={"branch_id": 2})
        self.assertEqual(403, r.status_code, r.text)
        for action, body in (("start", {}), ("deliver", {"collected_amount": 10}), ("fail", {"note": "x"}), ("cancel", {"note": "x"})):
            r = self.post(sale["id"], action, self.h["pharmacist"], **body)
            self.assertEqual(403, r.status_code, f"{action}: {r.text}")
            self.assertEqual("branch_forbidden", r.json()["code"])
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["pharmacist"], json={"driver_id": self.d2})
        self.assertEqual(403, r.status_code, r.text)

    # -- state machine edges ------------------------------------------------------

    def test_fail_before_start_and_after_failure(self):
        sale = self.order()
        self.assertEqual(409, self.post(sale["id"], "fail", note="too early").status_code)  # still assigned
        self.post(sale["id"], "start")
        self.assertEqual(200, self.post(sale["id"], "fail", note="no answer").status_code)
        self.assertEqual(200, self.post(sale["id"], "fail", note="retried submit").status_code)  # retry is safe
        self.assertEqual(409, self.post(sale["id"], "start").status_code)  # failed needs a reassignment first
        self.assertEqual(409, self.post(sale["id"], "deliver", collected_amount=10).status_code)

    def test_a_cancelled_order_is_terminal_for_the_driver(self):
        sale = self.order()
        self.assertEqual(200, self.post(sale["id"], "cancel", note="customer left").status_code)
        for action, body in (("start", {}), ("deliver", {"collected_amount": 10}), ("fail", {"note": "x"})):
            self.assertEqual(409, self.post(sale["id"], action, **body).status_code, action)
        events = [e["event"] for e in self.c.get(f"/api/sales/{sale['id']}/delivery", headers=self.h["admin"]).json()]
        self.assertEqual(["assigned", "cancelled"], events)

    def test_a_pickup_sale_has_no_delivery_side(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={"branch_id": 1, "payment_method": "cash",
                                                                     "amount_paid": 100000,
                                                                     "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        sale_id = r.json()["id"]
        self.assertEqual(400, self.c.get(f"/api/sales/{sale_id}/delivery", headers=self.h["admin"]).status_code)
        self.assertEqual(400, self.post(sale_id, "remit", amount=10).status_code)
        self.assertEqual(400, self.post(sale_id, "cancel", note="x").status_code)

    # -- retries and idempotency ----------------------------------------------------

    def test_the_same_idempotency_key_cannot_serve_two_deliveries(self):
        sale1, total1 = self.delivered()
        sale2, _ = self.delivered()
        headers = {**self.h["admin"], "Idempotency-Key": "edge-key-1"}
        first = self.c.post(f"/api/sales/{sale1['id']}/delivery/remit", headers=headers, json={"amount": total1})
        self.assertEqual(200, first.status_code, first.text)
        reused = self.c.post(f"/api/sales/{sale2['id']}/delivery/remit", headers=headers, json={"amount": 5})
        self.assertEqual(422, reused.status_code, reused.text)
        self.assertEqual("idempotency_key_reused", reused.json()["code"])

    def test_a_retried_delivery_does_not_add_the_door_shortfall_twice(self):
        sale = self.out_for_delivery(customer=True)
        total = float(sale["total_amount"])
        short = round(total - 10, 2)
        self.assertEqual(200, self.post(sale["id"], "deliver", collected_amount=short).status_code)
        self.assertEqual(200, self.post(sale["id"], "deliver", collected_amount=short).status_code)  # retried submit
        with self.db() as db:
            debt = float(db.get(Customer, self.customer_id).debt_balance or 0)
        self.assertAlmostEqual(10.0, debt, places=2)  # not 20

    # -- money rounding ----------------------------------------------------------------

    def test_door_cash_rounds_half_up_and_the_shortfall_follows_the_rounding(self):
        sale = self.out_for_delivery(customer=True)
        total = float(sale["total_amount"])
        collected = round(total - 10, 2) + 0.005  # e.g. 90.005 -> 90.01
        r = self.post(sale["id"], "deliver", collected_amount=collected)
        self.assertEqual(200, r.status_code, r.text)
        rounded = round(total - 10, 2) + 0.01
        self.assertAlmostEqual(rounded, float(r.json()["delivery_collected"]), places=2)
        with self.db() as db:
            debt = float(db.get(Customer, self.customer_id).debt_balance or 0)
        self.assertAlmostEqual(round(total - rounded, 2), debt, places=2)

    def test_a_handover_rounds_to_the_piaster_against_what_the_driver_owes(self):
        sale, total = self.delivered()
        # half a piaster over the debt rounds down and lands exactly on what is owed
        r = self.post(sale["id"], "remit", amount=round(total + 0.004, 3))
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["delivery_unremitted"]), places=2)

    def test_a_handover_over_the_rounded_debt_is_refused(self):
        sale, total = self.delivered()
        r = self.post(sale["id"], "remit", amount=round(total + 0.006, 3))
        self.assertEqual(409, r.status_code, r.text)
        self.assertEqual("remittance_exceeds_collected", r.json()["code"])

    def test_overcollection_at_the_door_is_recorded_and_remittable(self):
        # the customer hands the driver more than the bill (no change): the extra is real cash and enters the drawer
        sale = self.out_for_delivery()
        total = float(sale["total_amount"])
        over = round(total + 20, 2)
        r = self.post(sale["id"], "deliver", collected_amount=over)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(over, float(r.json()["delivery_unremitted"]), places=2)
        r = self.post(sale["id"], "remit", amount=over)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["delivery_unremitted"]), places=2)


if __name__ == "__main__":
    unittest.main()
