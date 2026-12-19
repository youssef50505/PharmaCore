"""The two ways a delivery ends without a delivery: `fail` and `cancel`.

Both routes existed with no test that built their URL (the census lint named them), so nothing pinned what they
do: which state they accept, which one they refuse, who may call them, and what a retry answers. These are the
terminal states of the order - a failed delivery has to be reassignable, a cancelled one must not lose the sale.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_terminal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'terminal.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DeliveryTerminalRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                   Medicine.controlled_class == "").first().id
            drivers = {}
            for name in ("drv1", "drv2"):
                u = User(username=name, full_name_en=name, full_name_ar=name,
                         password_hash=hash_password("pw12345678"), role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                d = Driver(name=name, phone="0100000" + name[-1], user_id=u.id, is_active=True)
                db.add(d)
                db.flush()
                drivers[name] = d.id
            db.commit()
            cls.d1, cls.d2 = drivers["drv1"], drivers["drv2"]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.drv1 = login(cls.c, "drv1", "pw12345678")
        cls.drv2 = login(cls.c, "drv2", "pw12345678")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text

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

    def fail(self, sale_id, headers=None, note="x"):
        """The URL is written out in full on purpose: the route census finds a route by the path a test builds,
        and a path assembled from an `{action}` variable leaves both terminal routes looking untested."""
        return self.c.post(f"/api/sales/{sale_id}/delivery/fail", headers=headers or self.admin, json={"note": note})

    def cancel(self, sale_id, headers=None, note="x"):
        return self.c.post(f"/api/sales/{sale_id}/delivery/cancel", headers=headers or self.admin, json={"note": note})

    def events(self, sale_id):
        return [e["event"] for e in self.c.get(f"/api/sales/{sale_id}/delivery", headers=self.admin).json()]

    # --- fail -----------------------------------------------------------------------------------------------

    def test_fail_takes_an_order_that_is_out_for_delivery_and_records_it(self):
        s = self.order()
        self.assertEqual(self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.drv1, json={}).status_code, 200)
        r = self.fail(s["id"], self.drv1, note="العميل مش موجود")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["delivery_status"], "failed")
        self.assertEqual(self.events(s["id"]), ["assigned", "out_for_delivery", "failed"])

    def test_fail_is_idempotent_and_the_order_can_go_out_again_with_another_driver(self):
        s = self.order()
        self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.drv1, json={})
        self.assertEqual(self.fail(s["id"], self.drv1, note="x").status_code, 200)
        again = self.fail(s["id"], self.drv1, note="x")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["delivery_status"], "failed")
        reassign = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.admin,
                               json={"driver_id": self.d2, "note": "retry"})
        self.assertEqual(reassign.status_code, 200, reassign.text)
        self.assertEqual(reassign.json()["delivery_status"], "assigned")

    def test_fail_refuses_an_order_that_never_left_the_counter(self):
        s = self.order()
        r = self.fail(s["id"], self.drv1, note="x")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "delivery_state_invalid")
        self.assertEqual(self.events(s["id"]), ["assigned"])

    def test_fail_refuses_a_driver_the_order_is_not_assigned_to(self):
        s = self.order()
        self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.drv1, json={})
        r = self.fail(s["id"], self.drv2, note="x")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "role_forbidden")
        self.assertEqual(self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.admin).json()[0]["event"],
                         "assigned")

    def test_fail_refuses_an_id_that_is_not_a_delivery_order(self):
        """An id that names nothing answers exactly like a sale that is not a delivery order: 400, not 404.

        Pinned as it behaves, not as it should: the caller cannot tell the two apart from the answer. If that
        ever becomes a 404 for a missing sale, this test is the one to change."""
        r = self.fail(999999, self.admin)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "not_a_delivery_order")

    # --- cancel ---------------------------------------------------------------------------------------------

    def test_cancel_takes_an_assigned_order_and_keeps_the_sale(self):
        s = self.order()
        r = self.cancel(s["id"], self.admin, note="العميل لغى")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["delivery_status"], "cancelled")
        self.assertEqual(self.events(s["id"]), ["assigned", "cancelled"])
        # cancelling the delivery is not voiding the invoice: the money the register took stays on the sale
        self.assertEqual(r.json()["total_amount"], s["total_amount"], "cancelling the delivery must not void the sale")
        self.assertEqual(r.json()["status"], s["status"])
        self.assertEqual(r.json()["amount_paid"], s["amount_paid"])

    def test_cancel_is_idempotent(self):
        s = self.order()
        self.assertEqual(self.cancel(s["id"], self.admin, note="x").status_code, 200)
        again = self.cancel(s["id"], self.admin, note="x")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["delivery_status"], "cancelled")

    def test_cancel_also_takes_an_order_whose_delivery_failed(self):
        s = self.order()
        self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.drv1, json={})
        self.fail(s["id"], self.drv1, note="x")
        r = self.cancel(s["id"], self.admin, note="x")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["delivery_status"], "cancelled")

    def test_cancel_refuses_an_order_that_is_with_the_driver(self):
        s = self.order()
        self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.drv1, json={})
        r = self.cancel(s["id"], self.admin, note="x")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "delivery_state_invalid")

    def test_cancel_refuses_a_driver_even_on_his_own_order(self):
        s = self.order()
        r = self.cancel(s["id"], self.drv1, note="x")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "role_forbidden")
        self.assertEqual(self.c.get(f"/api/sales/{s['id']}/delivery", headers=self.admin).json()[0]["event"],
                         "assigned")

    def test_cancel_refuses_an_id_that_is_not_a_delivery_order(self):
        """Same answer as `fail`: 400 `not_a_delivery_order` for an id that names nothing (see the note there)."""
        r = self.cancel(999999, self.admin)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "not_a_delivery_order")


if __name__ == "__main__":
    unittest.main()
