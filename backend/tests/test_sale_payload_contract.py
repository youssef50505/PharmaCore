"""The sale body the till actually sends, against the schema that now refuses unknown fields.

`SaleCreate`, `SaleItemIn` and `PaymentIn` carry `extra="forbid"` (#2103 family): a field the server never reads used
to be accepted and ignored, so a `discount` that was not `discount_amount` reached nothing while the customer paid
full price. The risk of that guard is the other direction - if the till sends one field the schema does not declare,
every sale in the shop starts coming back 422. This pins both edges on the real body:

  * the exact body `POSPage.tsx` builds (every key it can send, in the shape it sends it) is accepted, as a cashier
    and as the owner, with a single payment and with split payments;
  * one invented key is refused by name.

The body is the contract here, so it is written out literally rather than built from a helper: if the till grows a
key, this file has to grow with it, and that is the point.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sale_payload_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payload.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SalePayloadContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            m = Medicine(name_en="PAYLOAD", name_ar="حمولة", barcode="PL-1", purchase_price=50.0, selling_price=100.0,
                         min_stock=0)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="PL-B1", quantity=500,
                                 purchase_price=50.0, expiry_date=clock.today() + timedelta(days=400), status="active"))
            db.add(User(username="payloadcashier", full_name_en="PC", full_name_ar="ك",
                        password_hash=sec.hash_password("payload123"), role="cashier", branch_id=1, salary=1.0,
                        is_active=True))
            db.commit()
            cls.mid = m.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls._login("admin", "admin123")
        cls.cashier = cls._login("payloadcashier", "payload123")
        # the shop rate the body has to survive: set here, not inherited from the seed, so this file tests the
        # payload contract and nothing about demo data
        assert cls.c.put("/api/settings", headers=cls.admin, json={"settings": {"tax_rate": "14"}}).status_code == 200
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def _login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def till_body(self, **over):
        """`POSPage.tsx` builds exactly this, line by line, including the keys it only sometimes adds."""
        body = {
            "branch_id": 1,
            "customer_id": None,
            "items": [{"medicine_id": self.mid, "quantity": 1, "discount_amount": 0, "unit": "box", "unit_price": 100.0}],
            "discount_amount": 0,
            "tax_rate": 0,  # the till always sends 0; the server reads it as "the shop rate" (see #2117)
            "payment_method": "cash",
            "amount_paid": 114.0,
            "redeem_loyalty_points": 0,
            "notes": "",
            "customer_name": "",
            "customer_phone": "",
            "customer_address": "",
            "order_type": "pickup",
            "driver_id": None,
        }
        body.update(over)
        return body

    def test_the_till_body_is_accepted_as_a_cashier_and_as_the_owner(self):
        for who, headers in (("cashier", self.cashier), ("owner", self.admin)):
            r = self.c.post("/api/sales", headers=headers, json=self.till_body())
            self.assertEqual(r.status_code, 200, f"{who}: {r.text[:300]}")
            self.assertEqual(round(r.json()["tax_amount"], 2), 14.00, f"{who}: the shop rate, not a zero rate")
            self.assertEqual(round(r.json()["total_amount"], 2), 114.00)

    def test_split_payments_and_the_optional_keys_pass(self):
        r = self.c.post("/api/sales", headers=self.cashier, json=self.till_body(
            payments=[{"method": "cash", "amount": 60.0}, {"method": "card", "amount": 54.0}],
            payment_method="cash"))
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(round(r.json()["total_amount"], 2), 114.00)
        r = self.c.post("/api/sales", headers=self.cashier, json=self.till_body(
            controlled_dispensing=None, insurance_policy_id=None))
        self.assertEqual(r.status_code, 200, r.text[:300])

    def test_one_undeclared_key_is_refused_by_name(self):
        r = self.c.post("/api/sales", headers=self.cashier, json=self.till_body(extra_key="x"))
        self.assertEqual(r.status_code, 422, r.text[:300])
        self.assertIn("extra_key", r.text, "the refusal has to name the field, or nobody finds the client that sends it")
        r = self.c.post("/api/sales", headers=self.cashier, json=self.till_body(
            items=[{"medicine_id": self.mid, "quantity": 1, "discount_amount": 0, "unit": "box",
                    "unit_price": 100.0, "discount": 5}]))
        self.assertEqual(r.status_code, 422, "a `discount` that is not `discount_amount` is the #2103 case")
        self.assertIn("discount", r.text)
