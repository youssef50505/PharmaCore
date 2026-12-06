"""API contract for the delivery endpoints (the delivery page).

Pins the wire contract every client relies on:
  * every endpoint answers 401 `authentication_required` without a token,
  * each business refusal carries its documented status and `code` in the single error envelope,
  * every emitted `code` is a documented token from app/core/error_codes.py,
  * request-body bounds answer 422 `validation_error` with the failing field listed,
  * retried transitions and an Idempotency-Key replay return the current state without a new event,
  * the delivery role sees and touches only its own orders; other roles are gated by role and branch.

Behavior under test is the current one; a change here means the contract changed on purpose.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dcontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dcontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.error_codes import SPECIFIC_CODES, STATUS_CODES  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, DeliveryEvent, DeliveryRemittance, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

KNOWN_CODES = set(SPECIFIC_CODES) | set(STATUS_CODES.values())
ACTIONS = ("assign", "start", "deliver", "remit", "fail", "cancel")


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DeliveryApiContractTests(unittest.TestCase):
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
            ids = {}
            for name in ("dc1", "dc2"):
                u = User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                         role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                d = Driver(name=name, phone="0100000" + name[-1] * 4, user_id=u.id, is_active=True)
                db.add(d)
                db.flush()
                ids[name] = d.id
            idle = Driver(name="idle", phone="01099999999", is_active=False)
            cust = Customer(name_en="Door payer", name_ar="دافع", phone="01000000077", address="12 Nile St")
            db.add_all([idle, cust])
            db.commit()
            cls.d1, cls.d2, cls.inactive, cls.cust = ids["dc1"], ids["dc2"], idle.id, cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"admin": login(cls.c, "admin", "admin123"), "pharmacist": login(cls.c, "pharmacist", "pharma123"),
                 "cashier": login(cls.c, "cashier", "cash123"), "dc1": login(cls.c, "dc1", "pw12345678"),
                 "dc2": login(cls.c, "dc2", "pw12345678")}
        r = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers
    def order(self, driver=None, at_door=False, customer=False, qty=1):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if at_door else 100000, "order_type": "delivery",
                "driver_id": driver or self.d1, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": qty}]}
        if at_door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.cust
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def call(self, role, method, path, body=None, headers=None):
        h = dict(self.h[role]) if role else {}
        h.update(headers or {})
        return self.c.request(method, path, json=body, headers=h)

    def act(self, sale, action, role="admin", body=None, headers=None):
        return self.call(role, "POST", f"/api/sales/{sale['id']}/delivery/{action}", body if body is not None else {}, headers)

    def events(self, sale):
        return [e["event"] for e in self.call("admin", "GET", f"/api/sales/{sale['id']}/delivery").json()]

    def assert_error(self, r, status, code):
        self.assertEqual(status, r.status_code, r.text)
        body = r.json()
        self.assertEqual(code, body["code"], r.text)
        self.assertIn("detail", body)
        self.assertIn("request_id", body)
        self.assertIn(body["code"], KNOWN_CODES, "undocumented error code")

    # authentication
    def test_every_endpoint_needs_a_token(self):
        s = self.order()
        calls = [("GET", "/api/delivery/queue?branch_id=1"), ("GET", f"/api/sales/{s['id']}/delivery")]
        calls += [("POST", f"/api/sales/{s['id']}/delivery/{a}") for a in ACTIONS]
        for method, path in calls:
            r = self.call(None, method, path, {} if method == "POST" else None)
            self.assert_error(r, 401, "authentication_required")

    # validation
    def test_bodies_are_validated_and_list_the_failing_field(self):
        s = self.order()
        bad = [("assign", {}, "driver_id"), ("assign", {"driver_id": "x"}, "driver_id"),
               ("assign", {"driver_id": self.d1, "note": "n" * 256}, "note"),
               ("deliver", {"collected_amount": -1}, "collected_amount"),
               ("deliver", {"collected_amount": 1_000_001}, "collected_amount"),
               ("deliver", {"collected_amount": "abc"}, "collected_amount"),
               ("fail", {"note": "n" * 256}, "note"), ("cancel", {"note": "n" * 256}, "note"),
               ("remit", {}, "amount"), ("remit", {"amount": 0}, "amount"), ("remit", {"amount": -5}, "amount"),
               ("remit", {"amount": 1_000_001}, "amount")]
        for action, body, field in bad:
            with self.subTest(action=action, body=body):
                r = self.act(s, action, body=body)
                self.assert_error(r, 422, "validation_error")
                self.assertIn(field, str(r.json()["errors"]))
        self.assertEqual(["assigned"], self.events(s))  # nothing above may have written an event

    def test_non_numeric_path_and_query_are_422(self):
        self.assert_error(self.call("admin", "GET", "/api/sales/abc/delivery"), 422, "validation_error")
        self.assert_error(self.call("admin", "GET", "/api/delivery/queue"), 422, "validation_error")
        self.assert_error(self.call("admin", "GET", "/api/delivery/queue?branch_id=x"), 422, "validation_error")

    # business refusals
    def test_unknown_or_pickup_sale_is_not_a_delivery_order(self):
        pickup = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]}).json()
        for sale in (pickup, {"id": 99999999}):
            self.assert_error(self.act(sale, "start"), 400, "not_a_delivery_order")
            self.assert_error(self.call("admin", "GET", f"/api/sales/{sale['id']}/delivery"), 400, "not_a_delivery_order")

    def test_assign_refusals(self):
        s = self.order()
        self.assert_error(self.act(s, "assign", body={"driver_id": 999999}), 400, "delivery_driver_invalid")
        self.assert_error(self.act(s, "assign", body={"driver_id": self.inactive}), 400, "delivery_driver_invalid")
        for role in ("cashier", "dc1"):
            self.assert_error(self.act(s, "assign", role, {"driver_id": self.d2}), 403, "role_forbidden")
        self.assertEqual(200, self.act(s, "assign", "pharmacist", {"driver_id": self.d2}).status_code)
        # same driver again is a retry: no second event
        self.assertEqual(200, self.act(s, "assign", body={"driver_id": self.d2}).status_code)
        self.assertEqual(["assigned", "assigned"], self.events(s))

    def test_state_machine_refusals_use_one_code(self):
        s = self.order()
        self.assert_error(self.act(s, "deliver"), 409, "delivery_state_invalid")
        self.assert_error(self.act(s, "fail"), 409, "delivery_state_invalid")
        self.assertEqual(200, self.act(s, "start", "dc1").status_code)
        self.assert_error(self.act(s, "cancel"), 409, "delivery_state_invalid")
        self.assertEqual(200, self.act(s, "deliver", "dc1").status_code)
        self.assert_error(self.act(s, "start", "dc1"), 409, "delivery_state_invalid")
        self.assert_error(self.act(s, "fail", "dc1"), 409, "delivery_state_invalid")
        self.assert_error(self.act(s, "assign", body={"driver_id": self.d2}), 409, "delivery_already_done")

    def test_cannot_reassign_an_order_that_is_out_with_the_driver(self):
        s = self.order(self.d1)
        self.act(s, "start", "dc1")
        self.assert_error(self.act(s, "assign", body={"driver_id": self.d2}), 409, "delivery_state_invalid")
        self.assertEqual(["assigned", "out_for_delivery"], self.events(s))
        self.assertEqual(200, self.act(s, "fail", "dc1").status_code)  # the documented way: fail, then reassign
        moved = self.act(s, "assign", body={"driver_id": self.d2})
        self.assertEqual((200, self.d2), (moved.status_code, moved.json()["driver_id"]))

    def test_cancelled_order_refuses_assign_and_start(self):
        s = self.order()
        self.assertEqual(200, self.act(s, "cancel", body={"note": "gone"}).status_code)
        self.assert_error(self.act(s, "assign", body={"driver_id": self.d2}), 409, "delivery_cancelled")
        self.assert_error(self.act(s, "start"), 409, "delivery_state_invalid")

    def test_a_driver_only_touches_his_own_order(self):
        s = self.order(self.d1)
        for action in ("start", "deliver", "fail"):
            self.assert_error(self.act(s, action, "dc2"), 403, "role_forbidden")
        self.assert_error(self.act(s, "cancel", "dc1"), 403, "role_forbidden")
        self.assertEqual(["assigned"], self.events(s))

    def test_retries_return_the_current_state_without_a_new_event(self):
        s = self.order()
        for action in ("start", "start", "fail", "fail"):
            self.assertEqual(200, self.act(s, action, "dc1").status_code)
        self.assertEqual(["assigned", "out_for_delivery", "failed"], self.events(s))
        s2 = self.order()
        self.act(s2, "cancel")
        self.assertEqual("cancelled", self.act(s2, "cancel").json()["delivery_status"])
        self.assertEqual(["assigned", "cancelled"], self.events(s2))

    # cash at the door
    def test_remit_refusals_and_codes(self):
        paid = self.order()
        self.act(paid, "start", "dc1")
        self.act(paid, "deliver", "dc1")
        self.assert_error(self.act(paid, "remit", body={"amount": 1}), 400, "delivery_no_cash_due")
        door = self.order(at_door=True, customer=True)
        self.assert_error(self.act(door, "remit", body={"amount": 1}), 409, "delivery_not_delivered")
        self.act(door, "start", "dc1")
        self.assertEqual(200, self.act(door, "deliver", "dc1").status_code)
        self.assert_error(self.act(door, "remit", "dc1", {"amount": 1}), 403, "role_forbidden")
        owed = self.act(door, "remit", body={"amount": 0.01}).json()
        self.assertEqual(0.01, owed["delivery_remitted"])
        self.assert_error(self.act(door, "remit", body={"amount": owed["delivery_unremitted"] + 1}), 409, "remittance_exceeds_collected")

    def test_remit_idempotency_key_replay_and_reuse(self):
        a = self.order(at_door=True, customer=True)
        b = self.order(at_door=True, customer=True)
        for s in (a, b):
            self.act(s, "start", "dc1")
            self.act(s, "deliver", "dc1")
        first = self.act(a, "remit", body={"amount": 1}, headers={"Idempotency-Key": "dc-key-1"})
        self.assertEqual(200, first.status_code, first.text)
        replay = self.act(a, "remit", body={"amount": 1}, headers={"Idempotency-Key": "dc-key-1"})
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(1.0, replay.json()["delivery_remitted"])  # one handover, not two
        other = self.act(b, "remit", body={"amount": 1}, headers={"Idempotency-Key": "dc-key-1"})
        self.assert_error(other, 422, "idempotency_key_reused")
        db = SessionLocal()
        try:
            self.assertEqual(1, db.query(DeliveryRemittance).filter(DeliveryRemittance.sale_id == a["id"]).count())
            self.assertEqual(0, db.query(DeliveryRemittance).filter(DeliveryRemittance.sale_id == b["id"]).count())
        finally:
            db.close()

    def test_shortfall_without_a_customer_is_refused_with_its_code(self):
        s = self.order(at_door=True)
        self.act(s, "start", "dc1")
        self.assert_error(self.act(s, "deliver", "dc1", {"collected_amount": 0}), 409, "delivery_shortfall_needs_customer")
        self.assertEqual("out_for_delivery", self.call("admin", "GET", "/api/delivery/queue?branch_id=1").json()
                         and [o for o in self.call("admin", "GET", "/api/delivery/queue?branch_id=1").json() if o["id"] == s["id"]][0]["delivery_status"])

    # queue and history
    def test_queue_gates_and_shape(self):
        s = self.order(self.d1)
        for role in ("admin", "pharmacist", "cashier"):
            r = self.call(role, "GET", "/api/delivery/queue?branch_id=1")
            self.assertEqual(200, r.status_code, r.text)
            self.assertIn(s["id"], [o["id"] for o in r.json()])
        row = [o for o in self.call("admin", "GET", "/api/delivery/queue?branch_id=1").json() if o["id"] == s["id"]][0]
        for key in ("delivery_status", "driver_id", "cash_at_door", "delivery_remitted", "delivery_unremitted",
                    "delivery_expected", "delivery_events"):
            self.assertIn(key, row)
        self.assertNotIn("cost_price", str(row.get("items", [])), "the delivery page must not carry stock cost")
        self.assert_error(self.call("pharmacist", "GET", "/api/delivery/queue?branch_id=2"), 403, "branch_forbidden")
        # a driver sees only his own work and an empty list for another branch
        mine = {o["id"] for o in self.call("dc1", "GET", "/api/delivery/queue?branch_id=1").json()}
        theirs = {o["id"] for o in self.call("dc2", "GET", "/api/delivery/queue?branch_id=1").json()}
        self.assertIn(s["id"], mine)
        self.assertNotIn(s["id"], theirs)
        other = self.call("dc1", "GET", "/api/delivery/queue?branch_id=2")
        self.assertEqual(403, other.status_code, other.text)  # another branch is refused, never an empty 200
        self.assertIn(other.json()["code"], KNOWN_CODES)

    def test_history_is_only_for_the_order_driver_or_staff(self):
        s = self.order(self.d1)
        self.assertEqual(200, self.call("dc1", "GET", f"/api/sales/{s['id']}/delivery").status_code)
        r = self.call("dc2", "GET", f"/api/sales/{s['id']}/delivery")
        self.assertIn(r.status_code, (403, 404), "another driver must not read this order's events and notes: " + r.text)


if __name__ == "__main__":
    unittest.main()
