"""Sales: payment method whitelist, credit needs a customer, amount caps, line rounding adds up, receipt branch scope."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesval_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salesval.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SalesValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="b2staff", full_name_en="B2", full_name_ar="ب٢", password_hash=sec.hash_password("b2pass123"),
                        role="pharmacist", branch_id=2, salary=1.0, is_active=True))
            cust = Customer(name_en="Debtor", name_ar="مدين", phone="01000000099")
            db.add(cust)
            med = Medicine(name_en="Split Med", name_ar="دواء", barcode="SPLIT-1", purchase_price=5.0, selling_price=10.0, min_stock=0)
            db.add(med)
            db.flush()
            for i in range(3):  # three one-box batches, so one box line is split across three batches
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"S{i}", quantity=1, purchase_price=5.0,
                                     expiry_date=clock.today() + timedelta(days=100 + i), status="active"))
            db.commit()
            cls.cust_id, cls.split_med = cust.id, med.id
            cls.plain_med = db.query(Medicine).filter(Medicine.id != med.id, Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/auth/login", json={"username": "b2staff", "password": "b2pass123"})
        cls.h2 = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def ensure_open_shift(self):
        current = self.c.get("/api/shifts/current?branch_id=1", headers=self.h)
        self.assertEqual(current.status_code, 200, current.text)
        if current.json().get("shift") is None:
            opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
            self.assertEqual(opened.status_code, 200, opened.text)

    def sale(self, **over):
        self.ensure_open_shift()
        body = {"branch_id": 1, "items": [{"medicine_id": self.plain_med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=self.h, json=body)

    def count(self):
        db = SessionLocal()
        try:
            return db.query(Sale).count()
        finally:
            db.close()

    def test_delivery_role_cannot_sell(self):
        # The delivery role has no POS page: selling is for admin, pharmacist and assistant (cashier alias).
        r = self.c.post("/api/auth/login", json={"username": "delivery", "password": "deliver123"})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        before = self.count()
        resp = self.c.post("/api/sales", headers=h, json={
            "branch_id": 1, "items": [{"medicine_id": self.plain_med, "quantity": 1}],
            "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(resp.status_code, 403, resp.text)
        self.assertEqual(self.count(), before)

    def test_assistant_still_sells(self):
        r = self.c.post("/api/auth/login", json={"username": "assistant", "password": "assist123"})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.ensure_open_shift()
        resp = self.c.post("/api/sales", headers=h, json={
            "branch_id": 1, "items": [{"medicine_id": self.plain_med, "quantity": 1}],
            "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(resp.status_code, 200, resp.text)

    def test_unknown_payment_method_is_refused(self):
        before = self.count()
        for m in ("bitcoin", "", "CASH", "bank_transfer"):
            r = self.sale(payment_method=m)
            self.assertEqual(r.status_code, 400, (m, r.text))
        self.assertEqual(self.count(), before)

    def test_credit_sale_needs_a_customer_and_books_the_debt(self):
        before = self.count()
        self.assertEqual(self.sale(payment_method="credit", amount_paid=0).status_code, 400)
        self.assertEqual(self.count(), before)
        r = self.sale(payment_method="credit", amount_paid=0, customer_id=self.cust_id)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(db.get(Customer, self.cust_id).debt_balance, r.json()["total_amount"], places=2)
        finally:
            db.close()

    def test_absurd_amounts_are_refused(self):
        for over in ({"amount_paid": 1e15}, {"amount_paid": "NaN"}, {"discount_amount": 1e15},
                     {"items": [{"medicine_id": self.plain_med, "quantity": 10**9}]},
                     {"items": [{"medicine_id": self.plain_med, "quantity": 1, "discount_amount": 1e15}]}):
            self.assertEqual(self.sale(**over).status_code, 422, over)

    def test_split_line_discounts_add_up_to_the_item_discount(self):
        r = self.sale(items=[{"medicine_id": self.split_med, "quantity": 3, "discount_amount": 0.10}])
        self.assertEqual(r.status_code, 200, r.text)
        s = r.json()
        self.assertEqual(len(s["items"]), 3)
        self.assertAlmostEqual(sum(i["discount_amount"] for i in s["items"]), 0.10, places=2)
        self.assertAlmostEqual(sum(i["line_total"] for i in s["items"]), 29.90, places=2)
        # `Sale.subtotal` is the gross of the lines since #2088: the 0.10 discount is the Discount row's job, and the
        # lines carry it net, so the two agree at 29.90 = 30.00 - 0.10
        self.assertAlmostEqual(s["subtotal"], 30.00, places=2)
        self.assertAlmostEqual(s["total_amount"], 29.90, places=2)

    def test_sale_requires_open_shift(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # the sales this file made earlier keep no drawer, so the new shift does not inherit them
            db.query(Sale).update({"shift_id": None})
            db.commit()
        finally:
            db.close()
        before = self.count()
        body = {
            "branch_id": 1,
            "items": [{"medicine_id": self.plain_med, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        }
        response = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["code"], "shift_required")
        self.assertEqual(self.count(), before)

        # Closing a previously open shift must block sales just like having no shift.
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(opened.status_code, 200, opened.text)
        closed = self.c.post(
            f"/api/shifts/{opened.json()['id']}/close",
            headers=self.h,
            json={"counted_cash": 0},
        )
        self.assertEqual(closed.status_code, 200, closed.text)
        after_close = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(after_close.status_code, 409, after_close.text)
        self.assertEqual(after_close.json()["code"], "shift_required")
        self.assertEqual(self.count(), before)

    def test_receipt_pdf_is_not_visible_to_another_branch(self):
        sid = self.sale().json()["id"]
        self.assertEqual(self.c.get(f"/api/sales/{sid}/receipt/pdf", headers=self.h).status_code, 200)
        self.assertEqual(self.c.get(f"/api/sales/{sid}/receipt/pdf", headers=self.h2).status_code, 404)


if __name__ == "__main__":
    unittest.main()
