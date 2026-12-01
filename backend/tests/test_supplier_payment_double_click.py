"""A double-click or retry of the same supplier payment within seconds pays once; a different amount still pays."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_supdup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, Supplier, SupplierCreditNote, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SupplierPaymentDoubleClickTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            sup = db.query(Supplier).order_by(Supplier.id).first()
            sup.balance_due = 100.0
            db.commit()
            self.sid = sup.id
        finally:
            db.close()
        self.c = TestClient(app)
        t = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        self.h = {"Authorization": "Bearer " + t}

    def rows(self):
        with SessionLocal() as db:
            return db.query(SupplierPayment).filter(SupplierPayment.supplier_id == self.sid).count(), float(db.get(Supplier, self.sid).balance_due)

    def pay(self, amount):
        return self.c.post("/api/suppliers/payments", headers=self.h,
                           json={"supplier_id": self.sid, "amount": amount, "payment_method": "bank_transfer"})

    def test_double_click_pays_once(self):
        n0, _ = self.rows()
        a, b = self.pay(30), self.pay(30)
        self.assertEqual((a.status_code, b.status_code), (200, 200), (a.text, b.text))
        self.assertEqual(a.json(), b.json())
        self.assertEqual(self.rows(), (n0 + 1, 70.0))

    def test_double_click_of_the_last_payment_is_not_an_error(self):
        a, b = self.pay(100), self.pay(100)
        self.assertEqual((a.status_code, b.status_code), (200, 200), (a.text, b.text))
        self.assertEqual(self.rows()[1], 0.0)

    def test_a_different_amount_is_a_new_payment(self):
        n0, _ = self.rows()
        self.assertEqual(self.pay(30).status_code, 200)
        self.assertEqual(self.pay(20).status_code, 200)
        self.assertEqual(self.rows(), (n0 + 2, 50.0))

    def test_double_click_on_a_supplier_return_makes_one_credit_note(self):
        with SessionLocal() as db:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity >= 5, MedicineBatch.status == "active").first()
            b.supplier_id, bid, q0 = self.sid, b.id, b.quantity
            db.commit()
        body = {"batch_id": bid, "quantity": 2, "reason": "damaged"}
        a = self.c.post(f"/api/suppliers/{self.sid}/returns", headers=self.h, json=body)
        b2 = self.c.post(f"/api/suppliers/{self.sid}/returns", headers=self.h, json=body)
        self.assertEqual((a.status_code, b2.status_code), (200, 200), (a.text, b2.text))
        self.assertEqual(a.json()["credit_number"], b2.json()["credit_number"])
        with SessionLocal() as db:
            self.assertEqual(db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == self.sid).count(), 1)
            self.assertEqual(db.get(MedicineBatch, bid).quantity, q0 - 2)


if __name__ == "__main__":
    unittest.main()
