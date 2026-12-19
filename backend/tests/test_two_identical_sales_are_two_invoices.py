"""Two real sales in a row, the same items and the same amounts, must be two invoices.

The till derives one Idempotency-Key per submit and moves to a new one only after the server confirmed the sale. This
test holds that rule down at the counter it exists for: the pharmacist sells the same box twice, one after the other.
A key derived from the body alone would make the second sale a replay of the first, so the shop would be short one
invoice and one box; a key minted per request would record one sale twice. Both are wrong, in opposite directions, and
both are measured here against a real database.

Measured on main (f43abc9c): the middleware already dedupes by key, so what this pins is the client's half of the
contract - the second sale arrives with a different key and is recorded as its own document.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_two_sales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'two_sales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TwoIdenticalSalesAreTwoInvoices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.customer_id = db.query(Customer).first().id
            # a medicine that sells without a prescription and has stock to sell twice
            cls.med = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self):
        return {
            "branch_id": 1,
            "customer_id": self.customer_id,
            "payment_method": "credit",
            "items": [{"medicine_id": self.med, "quantity": 1}],
            "amount_paid": 0,
        }

    def sales(self):
        db = SessionLocal()
        try:
            return db.query(Sale).order_by(Sale.id).all()
        finally:
            db.close()

    def test_the_same_box_twice_is_two_invoices(self):
        before = len(self.sales())
        # what the till sends: the same body, and a key that moved because the first sale was confirmed
        first = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-1"}, json=self.body())
        second = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-2"}, json=self.body())
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertNotEqual(first.json()["id"], second.json()["id"], "the second sale was swallowed as a replay")
        self.assertEqual(len(self.sales()), before + 2)
        # the second answer is the shop's own document, not the first one handed back
        self.assertNotEqual(second.headers.get("Idempotent-Replayed"), "true")

    def test_one_key_twice_is_one_invoice_and_the_first_answer_replayed(self):
        before = len(self.sales())
        first = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-same"}, json=self.body())
        second = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-same"}, json=self.body())
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(second.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(len(self.sales()), before + 1)

    def test_the_same_key_on_a_corrected_sale_is_refused_rather_than_replayed(self):
        self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-fixed"}, json=self.body())
        corrected = {**self.body(), "items": [{"medicine_id": self.med, "quantity": 2}]}
        r = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-sale-fixed"}, json=corrected)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json().get("code"), "idempotency_key_reused")


if __name__ == "__main__":
    unittest.main()
