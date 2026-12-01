"""Delivery page QA: edge cases around who may see, move and take cash for a delivery order.

Cases are listed in docs/qa/delivery-test-cases.md (TC-DL-xxx). Isolated temporary SQLite database.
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
from app.models import Customer, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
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
            ids = {}
            for name in ("e1", "e2"):
                u = User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                         role="delivery", branch_id=1, is_active=True)
                db.add(u)
                db.flush()
                d = Driver(name=name, phone="0100000100" + name[-1], user_id=u.id, is_active=True)
                db.add(d)
                db.flush()
                ids[name] = d.id
            cust = Customer(name_en="Edge", name_ar="حافة", phone="01000000077", address="1 Nile St")
            db.add(cust)
            db.commit()
            self.d1, self.d2, self.customer_id = ids["e1"], ids["e2"], cust.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "e1": ("e1", "pw12345678"), "e2": ("e2", "pw12345678"),
                                        "cashier": ("cashier", "cash123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, opened.status_code, opened.text)

    def order(self, door=True, driver=None, customer=True):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if door else 100000, "order_type": "delivery",
                "driver_id": driver or self.d1, "customer_address": "1 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        if door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def act(self, sale, action, who="admin", **body):
        return self.c.post(f"/api/sales/{sale['id']}/delivery/{action}", headers=self.h[who], json=body)




    def test_a_remittance_key_used_on_another_order_is_422(self):  # TC-DL-016
        a, b = self.order(), self.order()
        for s in (a, b):
            self.act(s, "start")
            self.act(s, "deliver", collected_amount=float(s["total_amount"]))
        hdr = dict(self.h["admin"], **{"Idempotency-Key": "edge-key-1"})
        ok = self.c.post(f"/api/sales/{a['id']}/delivery/remit", headers=hdr, json={"amount": 1})
        self.assertEqual(200, ok.status_code, ok.text)
        bad = self.c.post(f"/api/sales/{b['id']}/delivery/remit", headers=hdr, json={"amount": 1})
        self.assertEqual(422, bad.status_code, bad.text)


    def test_a_register_paid_order_records_no_door_cash(self):  # TC-DL-020
        s = self.order(door=False)
        self.act(s, "start", "e1")
        r = self.act(s, "deliver", "e1", collected_amount=999)
        self.assertEqual(200, r.status_code, r.text)
        row = r.json()
        self.assertFalse(row["cash_at_door"])
        self.assertEqual(0.0, row["delivery_unremitted"])
        refused = self.act(s, "remit", amount=1)
        self.assertEqual(400, refused.status_code, refused.text)
        self.assertEqual("delivery_no_cash_due", refused.json()["code"])



if __name__ == "__main__":
    unittest.main()
