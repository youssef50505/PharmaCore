"""A return that names a batch which does not exist is refused, it does not open one (#2448).

Naming a numeric `batch_id` that belongs to nobody is already refused (400 batch_mismatch). Naming a `batch_number`
and an expiry that match nothing invented a batch instead: stock went 9 to 10, the customer's debt was settled by the
refund, and the invented lot then sold at full price with a normal cost and a normal-looking journal entry. Nothing in
the sale said where those goods came from, because nothing ever delivered them.

The rule: a name that matches no lot is refused exactly like an id that matches no lot, unless the caller says it is
opening one (`create_missing_batch`). A pharmacy that really takes back a lot it never stocked says so on purpose.

Every refusal is checked against the data, not the status code alone: a 400 that still leaves a half-written batch is
not a fix.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ghost2448_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ghost.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


_SEQ = [0]


def _next_id() -> int:
    """A counter, not `hash(name)`: Python randomises string hashing per process, so two names could share a number
    and the test would fail for a reason nobody can reproduce (#2586)."""
    _SEQ[0] += 1
    return _SEQ[0]



class GhostBatch2448(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.expiry = clock.today() + timedelta(days=300)
            med = Medicine(name_en="GHOST-ITEM", name_ar="صنف", barcode="GHOST-01", purchase_price=50,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                           strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.flush()
            cls.med_id = med.id
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SEED-1", quantity=10, loose_units=0,
                                 initial_quantity=10, purchase_price=50, expiry_date=cls.expiry, status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 1000})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers
    def new_customer(self, name):
        r = self.c.post("/api/customers", headers=self.h,
                        json={"name_en": name, "name_ar": name, "address": "شارع 1",
                              "phone": "01000000" + str(_next_id()).zfill(3)})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()["id"]

    def credit_sale(self, customer_id, boxes):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "customer_id": customer_id, "payment_method": "credit",
                              "items": [{"medicine_id": self.med_id, "quantity": boxes}], "amount_paid": 0})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def debt(self, customer_id):
        with SessionLocal() as db:
            return Decimal(str(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance or 0))

    def batches(self):
        with SessionLocal() as db:
            return sorted((b.batch_number, b.quantity) for b in
                          db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id).all())

    def on_hand(self):
        return sum(q for _, q in self.batches())

    def ghost_return(self, customer_id, number="GHOST-1", **extra):
        body = {"branch_id": 1, "customer_id": customer_id, "refund_method": "cash", "reason": "no invoice",
                "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                           "batch_number": number, "expiry_date": self.expiry.isoformat()}]}
        body.update(extra)
        return self.c.post("/api/returns", headers=self.h, json=body)

    # -- tests
    def test_the_item_path_refuses_a_batch_name_that_does_not_exist(self):
        customer = self.new_customer("Ghost Item Path")
        self.credit_sale(customer, 2)
        before = (self.batches(), self.on_hand(), self.debt(customer))
        r = self.ghost_return(customer, number="GHOST-ITEM")
        self.assertEqual(400, r.status_code, r.text[:300])
        self.assertEqual("batch_mismatch", r.json().get("code"), r.text[:300])
        # the invariant, not the code: no batch opened, no stock invented, no debt settled
        self.assertEqual(before[0], self.batches(), "a refused return still opened a batch")
        self.assertEqual(before[1], self.on_hand(), "a refused return still changed the stock on hand")
        self.assertEqual(before[2], self.debt(customer), "a refused return still settled the customer's debt")

    def test_the_whole_invoice_path_refuses_the_same_name(self):
        customer = self.new_customer("Ghost Invoice Path")
        sale = self.credit_sale(customer, 2)
        before = (self.batches(), self.on_hand(), self.debt(customer))
        r = self.ghost_return(customer, number="GHOST-INVOICE", sale_id=sale.get("id") or sale.get("sale", {}).get("id"))
        self.assertEqual(400, r.status_code, r.text[:300])
        self.assertEqual("batch_mismatch", r.json().get("code"), r.text[:300])
        self.assertEqual(before[0], self.batches(), "a refused return still opened a batch")
        self.assertEqual(before[1], self.on_hand(), "a refused return still changed the stock on hand")
        self.assertEqual(before[2], self.debt(customer), "a refused return still settled the customer's debt")

    def test_the_invoice_linked_route_never_invents_a_batch(self):
        """Its lines name a sale line, never a lot, so the ghost has no way in - pinned so it stays that way."""
        customer = self.new_customer("Ghost Linked Route")
        sale = self.credit_sale(customer, 1)
        sale_id = sale.get("id") or sale.get("sale", {}).get("id")
        with SessionLocal() as db:
            from app.models import SaleItem
            item_id = db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id).first()[0]
        before = self.batches()
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "no invoice"})
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertEqual([n for n, _ in before], [n for n, _ in self.batches()], "the linked route opened a batch")

    def test_an_explicit_creation_flag_opens_the_lot_on_purpose(self):
        """The pharmacy that really takes back a lot it never stocked says so, and only then is a lot opened."""
        customer = self.new_customer("Ghost Explicit")
        self.credit_sale(customer, 1)
        before = self.on_hand()
        r = self.ghost_return(customer, number="GHOST-EXPLICIT",
                              items=[{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                                      "batch_number": "GHOST-EXPLICIT", "expiry_date": self.expiry.isoformat(),
                                      "create_missing_batch": True}])
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertIn("GHOST-EXPLICIT", [n for n, _ in self.batches()])
        self.assertEqual(before + 1, self.on_hand())


    def test_the_lot_opened_on_purpose_is_not_sellable_at_a_price_nobody_set(self):
        """A lot with no selling price sells at the medicine price silently (#2442). The one opened here carries the
        medicine's own shelf price, so what the till charges is written on the batch."""
        customer = self.new_customer("Ghost Priced")
        self.credit_sale(customer, 1)
        r = self.ghost_return(customer, number="GHOST-PRICED",
                              items=[{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                                      "batch_number": "GHOST-PRICED", "expiry_date": self.expiry.isoformat(),
                                      "create_missing_batch": True}])
        self.assertEqual(200, r.status_code, r.text[:300])
        with SessionLocal() as db:
            batch = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "GHOST-PRICED").first()
            med_price = db.query(Medicine).filter(Medicine.id == self.med_id).first().selling_price
            self.assertIsNotNone(batch.selling_price, "the lot opened with no selling price at all")
            self.assertEqual(Decimal(str(med_price)), Decimal(str(batch.selling_price)))
        # and what the till charges from it is that price, on a full box: 100.00 net + 14% = 114.00
        sale = self.c.post("/api/sales", headers=self.h,
                           json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                                 "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(200, sale.status_code, sale.text[:300])
        self.assertEqual(114.00, float(sale.json().get("sale", sale.json())["total_amount"]))


if __name__ == "__main__":
    unittest.main()
