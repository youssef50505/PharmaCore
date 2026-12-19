"""A parked cart may not promise money the till would refuse, and a short cart may still be parked.

The discount cap and the customer's credit limit are promises about money, and the held slip is what the counter
hands the customer - the held-invoice list shows its estimate - so a cart the person parking it could never ring
must not become paper in a customer's hand. Stock is deliberately the other way round: a pharmacy parks a cart for
something arriving on the next delivery, so a short cart is a real order, it parks, and the sale refuses it when it
is rung. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_holdrefuse_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'holdrefuse.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class HoldRefusesWhatTheSaleWouldRefuseTests(unittest.TestCase):
    n = 0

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
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            med.selling_price = 50.00  # two boxes make a round 100.00, so a percentage reads off the total
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {
            "admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
            "cashier": ("cashier", "cash123"),
        })
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(200, opened.status_code, opened.text)

        # Deliberate: this file measures the hold limits, not VAT. Pin the rate to zero here instead of
        # inheriting whatever the seed charges, so the cap arithmetic reads off round numbers.
        pinned = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"tax_rate": "0"}})
        self.assertEqual(200, pinned.status_code, pinned.text)

    # --- helpers -------------------------------------------------------------------------------------------------
    def _body(self, discount=0.0, qty=2, customer=None, method="cash", amount_paid=100.0):
        return {"branch_id": 1, "payment_method": method, "discount_amount": discount, "amount_paid": amount_paid,
                "customer_id": customer, "items": [{"medicine_id": self.med_id, "quantity": qty}]}

    def _hold(self, role, **kw):
        return self.c.post("/api/held-invoices", headers=self.h[role], json=self._body(**kw))

    def _sale(self, role, **kw):
        return self.c.post("/api/sales", headers=self.h[role], json=self._body(**kw))

    def customer(self, limit=None):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.h["admin"],
                        json={"name_en": f"Park{self.n}", "phone": f"0150000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(200, r.status_code, r.text)
        cid = r.json()["id"]
        if limit is not None:
            rows = self.c.get("/api/customers", headers=self.h["admin"]).json()
            rows = rows if isinstance(rows, list) else rows["items"]
            etag = next(r for r in rows if r["id"] == cid)["etag"]
            put = self.c.put(f"/api/customers/{cid}", headers={**self.h["admin"], "If-Match": etag},
                             json={"credit_limit": limit})
            self.assertEqual(200, put.status_code, put.text)
        return cid

    # --- the discount cap ----------------------------------------------------------------------------------------
    def test_a_cashier_cannot_park_a_cart_above_the_cashier_cap(self):
        refused = self._hold("cashier", discount=15.00)  # 15% of 100.00
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("discount_cap_cashier", refused.json().get("code"))

    def test_a_cashier_can_park_a_cart_inside_the_cashier_cap(self):
        parked = self._hold("cashier", discount=10.00)  # exactly 10%
        self.assertEqual(200, parked.status_code, parked.text)
        self.assertAlmostEqual(parked.json()["estimated_total"], 90.00, places=2)

    def test_a_pharmacist_cannot_park_a_cart_that_needs_an_admin(self):
        refused = self._hold("pharmacist", discount=25.00)  # 25% of 100.00
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("discount_needs_admin", refused.json().get("code"))

    def test_the_owner_can_park_the_discount_the_owner_can_ring(self):
        parked = self._hold("admin", discount=25.00)
        self.assertEqual(200, parked.status_code, parked.text)
        self.assertAlmostEqual(parked.json()["estimated_total"], 75.00, places=2)

    # --- stock is the other way round: a short cart is an order waiting on a delivery ---------------------------
    def test_a_cart_short_of_stock_still_parks_because_the_order_is_being_taken(self):
        parked = self._hold("cashier", qty=5000)  # more than the shelf holds: a delivery is coming
        self.assertEqual(200, parked.status_code, parked.text)
        self.assertEqual("held", parked.json()["status"])
        sale = self._sale("cashier", qty=5000)  # the refusal belongs at the till, when the cart is rung
        self.assertEqual(400, sale.status_code, sale.text)
        self.assertEqual("stock_insufficient", sale.json().get("code"))

    # --- the customer's credit limit -----------------------------------------------------------------------------
    def test_a_park_cannot_promise_credit_past_the_customer_limit(self):
        cu = self.customer(limit=10.00)
        refused = self._hold("cashier", customer=cu, method="credit", amount_paid=0.0)  # 100.00 of debt on a 10.00 limit
        self.assertEqual(400, refused.status_code, refused.text)
        self.assertEqual("credit_limit_exceeded", refused.json().get("code"))
        sale = self._sale("cashier", customer=cu, method="credit", amount_paid=0.0)
        self.assertEqual(400, sale.status_code, sale.text)
        self.assertEqual("credit_limit_exceeded", sale.json().get("code"))

    # --- a cart inside every limit -------------------------------------------------------------------------------
    def test_a_cart_inside_every_limit_still_parks_with_its_price(self):
        cu = self.customer(limit=1000.00)
        parked = self._hold("cashier", discount=10.00, customer=cu, method="credit", amount_paid=0.0)
        self.assertEqual(200, parked.status_code, parked.text)
        self.assertAlmostEqual(parked.json()["estimated_total"], 90.00, places=2)
        self.assertEqual("held", parked.json()["status"])

    # --- the refusal has to be usable ----------------------------------------------------------------------------
    def test_the_park_refusal_says_who_has_to_ring_the_sale(self):
        cashier = self._hold("cashier", discount=15.00)
        self.assertEqual(403, cashier.status_code, cashier.text)
        detail = cashier.json()["detail"]
        self.assertNotIn("approval", detail.lower(), f"no approval path exists to promise: {detail}")
        self.assertIn("pharmacist", detail)
        ar = translate_detail(detail)
        self.assertNotEqual(ar, detail, "the cashier refusal has an Arabic detail")
        self.assertIn("الصيدلي", ar)
        self.assertIn("نادي", ar, f"the Arabic detail has to tell the cashier to call someone over: {ar}")

        pharmacist = self._hold("pharmacist", discount=25.00)
        self.assertEqual(403, pharmacist.status_code, pharmacist.text)
        self.assertEqual("discount_needs_admin", pharmacist.json().get("code"))
        detail = pharmacist.json()["detail"]
        self.assertNotIn("approval", detail.lower(), f"no approval path exists to promise: {detail}")
        self.assertIn("admin", detail)
        ar = translate_detail(detail)
        self.assertNotEqual(ar, detail, "the owner-cap refusal has an Arabic detail")
        self.assertIn("نادي", ar, f"the Arabic detail has to say who to call over: {ar}")


if __name__ == "__main__":
    unittest.main()
