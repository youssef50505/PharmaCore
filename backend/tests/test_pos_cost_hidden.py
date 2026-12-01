"""Invoices never carry the purchase cost or profit to a role that must not see them (TC-POS-SEC-30..33)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_poscost_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'poscost.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Driver, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

COST_KEYS = ("total_cost", "profit", "unit_cost")


def leaks(obj):
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in COST_KEYS:
                found.append(k)
            found += leaks(v)
    elif isinstance(obj, list):
        for x in obj:
            found += leaks(x)
    return found


class PosCostHiddenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for name, role in (("assist", "assistant"), ("pharm", "pharmacist"), ("drv", "delivery")):
                db.add(User(username=name, full_name_en=name, full_name_ar=name, password_hash=sec.hash_password("pw12345678"),
                            role=role, branch_id=1, salary=1.0, is_active=True))
            med = Medicine(name_en="Cost Med", name_ar="دواء", barcode="COST-1", purchase_price=5.0, selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="C", quantity=500, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med = med.id
            drv = db.query(User).filter(User.username == "drv").first()
            d = Driver(name="drv", phone="01000000", user_id=drv.id, is_active=True)
            db.add(d)
            db.commit()
            cls.driver = d.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for u, p in (("admin", "admin123"), ("assist", "pw12345678"), ("pharm", "pw12345678")):
            cls.h[u] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, who, **over):
        body = {"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}], "payment_method": "cash", "amount_paid": 1000}
        body.update(over)
        return self.c.post("/api/sales", headers=self.h[who], json=body)

    def test_30_assistant_sale_list_refund_and_replay_carry_no_cost(self):
        r = self.sale("assist", idempotency_key="cost-k1")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(leaks(r.json()), [])
        replay = self.sale("assist", idempotency_key="cost-k1")
        self.assertEqual(leaks(replay.json()), [])
        self.assertEqual(leaks(self.c.get("/api/sales", headers=self.h["assist"]).json()), [])
        refunded = self.c.post(f"/api/sales/{r.json()['id']}/refund", headers=self.h["assist"])
        self.assertEqual(refunded.status_code, 200, refunded.text)
        self.assertEqual(leaks(refunded.json()), [])

    def test_31_owner_and_pharmacist_still_see_cost(self):
        for who in ("admin", "pharm"):
            r = self.sale(who)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("total_cost", r.json(), who)
            self.assertIn("profit", r.json(), who)

    def test_32_delivery_queue_carries_no_cost(self):
        r = self.sale("admin", order_type="delivery", driver_id=self.driver, customer_name="A", customer_phone="01000000000", customer_address="12 Nile Street")
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        for who in ("admin", "assist"):
            q = self.c.get("/api/delivery/queue?branch_id=1", headers=self.h[who])
            self.assertEqual(q.status_code, 200, q.text)
            self.assertEqual(leaks(q.json()), [], who)
            self.assertEqual(leaks(self.c.get(f"/api/sales/{sid}/delivery", headers=self.h[who]).json()), [], who)


if __name__ == "__main__":
    unittest.main()
