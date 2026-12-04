"""An order may only be assigned to a driver whose login can work that order's branch.

A delivery login is scoped to its own branch: `test_delivery_api_contract` asserts that another branch's queue is
refused with 403, never an empty 200, and `start` runs the same branch guard. So assigning a branch-1 order to a
branch-2 driver strands it: he taps Start delivery and gets "branch_forbidden", and the pharmacist has to notice
and reassign while the customer waits. The assign step has to refuse it up front, in Arabic, the way the other
delivery refusals are worded.

A driver with no login (`user_id` NULL) has no branch of his own: staff record his runs, so he stays assignable.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_branch_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dbranch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryDriverBranch(unittest.TestCase):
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
            self.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                    Medicine.controlled_class == "").first().id
            u1 = User(username="drvb1", full_name_en="Branch one driver", full_name_ar="سائق فرع ١",
                      password_hash=hash_password("pw12345678"), role="delivery", branch_id=1, is_active=True)
            u2 = User(username="drvb2", full_name_en="Branch two driver", full_name_ar="سائق فرع ٢",
                      password_hash=hash_password("pw12345678"), role="delivery", branch_id=2, is_active=True)
            db.add_all([u1, u2])
            db.flush()
            d1 = Driver(name="سائق الفرع الأول", phone="01000000011", user_id=u1.id, is_active=True)
            d2 = Driver(name="سائق الفرع التاني", phone="01000000012", user_id=u2.id, is_active=True)
            free = Driver(name="سائق بدون حساب", phone="01000000013", user_id=None, is_active=True)
            db.add_all([d1, d2, free])
            cust = Customer(name_en="Door payer", name_ar="دافع", phone="01000000056", address="12 Nile St")
            db.add(cust)
            db.commit()
            self.d1, self.d2, self.free = d1.id, d2.id, free.id
            self.customer_id = cust.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "drvb1": ("drvb1", "pw12345678"),
                                        "drvb2": ("drvb2", "pw12345678")})
        r = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, r.status_code, r.text)

    def order(self, driver):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0, "order_type": "delivery",
                "driver_id": driver, "customer_address": "12 Nile St", "collect_at_door": True,
                "customer_id": self.customer_id,
                "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def status_of(self, sale):
        r = self.c.get("/api/delivery/queue?branch_id=1", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        return next(o for o in r.json() if o["id"] == sale["id"])

    def test_assign_refuses_a_driver_from_another_branch(self):
        s = self.order(self.d1)
        r = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.d2})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("delivery_driver_other_branch", r.json().get("code") or r.json().get("detail", {}).get("code"))
        # the refused driver did not take the order: it stays with the driver it was created for
        row = self.status_of(s)
        self.assertEqual("assigned", row["delivery_status"])
        self.assertEqual(self.d1, row["driver_id"])

    def test_assign_still_takes_a_driver_with_no_login(self):
        s = self.order(self.d1)
        r = self.c.post(f"/api/sales/{s['id']}/delivery/assign", headers=self.h["admin"], json={"driver_id": self.free})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual("assigned", r.json().get("delivery_status"))

    def test_a_branch_two_driver_cannot_start_a_branch_one_order(self):
        """The reason the assign guard exists: the branch guard already refuses the start, so the order would strand."""
        s = self.order(self.d2)
        r = self.c.post(f"/api/sales/{s['id']}/delivery/start", headers=self.h["drvb2"])
        self.assertEqual(403, r.status_code, r.text)


if __name__ == "__main__":
    unittest.main()
