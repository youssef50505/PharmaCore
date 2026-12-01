"""Delivery orders: negative cases that stay after de-duplicating against the other crews' PRs.

What deliberately is NOT here (covered elsewhere, first PR named):
- positive/zero/huge handover amounts and the open-drawer rule -> #420 (TC-DL-017) and #421 (TC-DEL-21)
- negative/huge collected amounts -> #420 (TC-DL-019)
- assigning an inactive driver -> #420 (TC-DL-021)
- an idempotency key reused across orders -> #420 (TC-DL-016) and #424
- assistant queue view + assign/cancel refusal -> #421 (TC-DEL-01)
- cancelled orders leaving the queue and refusing start -> #421 (TC-DEL-16)
- over-collection refusal, sub-cent handover refusal, loyalty points in parts -> #424 (changes that behavior)

What stays: non-finite JSON amounts, over-long notes, unknown drivers, a driver deactivated
mid-assignment, the ghost courier login, the assistant as cashier, cross-branch probes, cash
privacy between drivers for unremitted money, and the pickup/cancelled/shortfall-retry edges.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_neg_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dneg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryNegativeCaseTests(unittest.TestCase):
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
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000055", address="12 Nile St")
            db.add(customer)
            db.commit()
            self.d1, self.d2 = drivers["edrv1"], drivers["edrv2"]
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

    def order(self, customer=False, driver=None):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0,
                "order_type": "delivery", "driver_id": driver or self.d1, "customer_address": "12 Nile St",
                "collect_at_door": True, "items": [{"medicine_id": self.med_id, "quantity": 2}]}
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def post(self, sale_id, action, headers=None, **body):
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers=headers or self.h["admin"], json=body)

    def raw_post(self, sale_id, action, body_text):
        # a hostile client can send JSON literals the standard encoders refuse (NaN, Infinity)
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers={**self.h["admin"], "Content-Type": "application/json"},
                           content=body_text)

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

    # -- hostile input ---------------------------------------------------------

    def test_non_finite_amounts_are_rejected(self):
        sale, _ = self.delivered()
        for literal in ("NaN", "Infinity", "-Infinity"):
            r = self.raw_post(sale["id"], "remit", f'{{"amount": {literal}}}')
            self.assertEqual(422, r.status_code, f"remit {literal}: {r.text}")
        sale2 = self.out_for_delivery()
        for literal in ("NaN", "Infinity", "-Infinity"):
            r = self.raw_post(sale2["id"], "deliver", f'{{"collected_amount": {literal}}}')
            self.assertEqual(422, r.status_code, f"deliver {literal}: {r.text}")
        q = self.c.get("/api/delivery/queue", headers=self.h["admin"], params={"branch_id": 1}).json()
        self.assertEqual("out_for_delivery", {o["id"]: o for o in q}[sale2["id"]]["delivery_status"])

    def test_notes_longer_than_255_characters_are_rejected(self):
        sale = self.order()
        long_note = "x" * 300
        self.assertEqual(422, self.c.post(f"/api/sales/{sale['id']}/delivery/assign",
                                          headers=self.h["admin"], json={"driver_id": self.d2, "note": long_note}).status_code)
        self.post(sale["id"], "start")
        self.assertEqual(422, self.post(sale["id"], "fail", note=long_note).status_code)
        self.assertEqual(422, self.post(sale["id"], "cancel", note=long_note).status_code)

    def test_assign_rejects_an_unknown_driver(self):
        sale = self.order()
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": 999999})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("delivery_driver_invalid", r.json()["code"])

    # -- driver state ------------------------------------------------------------

    def test_a_deactivated_driver_cannot_move_his_order_but_staff_can_reassign(self):
        sale = self.order()  # assigned to d1
        with SessionLocal() as db:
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

    # -- roles -------------------------------------------------------------------

    def test_the_assistant_cannot_drive_but_takes_the_cash(self):
        # the assistant is the cashier in the 4-role model: the handover is his, the driving is not
        sale = self.order()
        self.assertEqual(403, self.post(sale["id"], "start", self.h["assistant"]).status_code)
        self.post(sale["id"], "start")
        self.assertEqual(403, self.post(sale["id"], "deliver", self.h["assistant"], collected_amount=10).status_code)
        self.assertEqual(403, self.post(sale["id"], "fail", self.h["assistant"], note="x").status_code)
        total = float(sale["total_amount"])
        self.assertEqual(200, self.post(sale["id"], "deliver", collected_amount=total).status_code)
        r = self.post(sale["id"], "remit", self.h["assistant"], amount=total)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["delivery_unremitted"]), places=2)

    def test_a_driver_cannot_see_another_drivers_unremitted_cash(self):
        sale, _ = self.delivered()  # d1 still holds the door cash
        q2 = {o["id"] for o in self.c.get("/api/delivery/queue", headers=self.h["drv2"], params={"branch_id": 1}).json()}
        self.assertNotIn(sale["id"], q2)
        q1 = {o["id"] for o in self.c.get("/api/delivery/queue", headers=self.h["drv1"], params={"branch_id": 1}).json()}
        self.assertIn(sale["id"], q1)

    # -- branches ------------------------------------------------------------------

    def test_a_pharmacist_cannot_touch_another_branchs_orders(self):
        sale = self.order()
        with SessionLocal() as db:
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

    # -- state machine edges ---------------------------------------------------------

    def test_fail_before_start_is_refused(self):
        sale = self.order()
        r = self.post(sale["id"], "fail", note="too early")
        self.assertEqual(409, r.status_code, r.text)
        self.assertEqual("delivery_state_invalid", r.json()["code"])

    def test_a_cancelled_order_cannot_be_driven(self):
        sale = self.order()
        self.assertEqual(200, self.post(sale["id"], "cancel", note="customer left").status_code)
        for action, body in (("deliver", {"collected_amount": 10}), ("fail", {"note": "x"})):
            r = self.post(sale["id"], action, **body)
            self.assertEqual(409, r.status_code, action)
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

    # -- retries and rounding ------------------------------------------------------------

    def test_a_retried_delivery_does_not_add_the_door_shortfall_twice(self):
        sale = self.out_for_delivery(customer=True)
        total = float(sale["total_amount"])
        short = round(total - 10, 2)
        self.assertEqual(200, self.post(sale["id"], "deliver", collected_amount=short).status_code)
        self.assertEqual(200, self.post(sale["id"], "deliver", collected_amount=short).status_code)  # retried submit
        with SessionLocal() as db:
            debt = float(db.get(Customer, self.customer_id).debt_balance or 0)
        self.assertAlmostEqual(10.0, debt, places=2)  # not 20

    def test_door_cash_rounds_half_up_and_the_shortfall_follows_the_rounding(self):
        sale = self.out_for_delivery(customer=True)
        total = float(sale["total_amount"])
        collected = round(total - 10, 2) + 0.005  # e.g. 90.005 -> 90.01
        r = self.post(sale["id"], "deliver", collected_amount=collected)
        self.assertEqual(200, r.status_code, r.text)
        rounded = round(total - 10, 2) + 0.01
        self.assertAlmostEqual(rounded, float(r.json()["delivery_collected"]), places=2)
        with SessionLocal() as db:
            debt = float(db.get(Customer, self.customer_id).debt_balance or 0)
        self.assertAlmostEqual(round(total - rounded, 2), debt, places=2)


if __name__ == "__main__":
    unittest.main()
