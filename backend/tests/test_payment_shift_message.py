"""A cash debt payment with no open shift says so in its own words, in Arabic.

`record_payment` let the drawer lookup's `shift_required` through unchanged, so the till showed "Open a shift for this
branch before recording a sale." - English only, and about a sale the cashier is not making (#1779). Isolated DB."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payshift_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'p.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PaymentShiftMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            c = Customer(name_en="Payer", name_ar="دافع", phone="01000000999", phone_key="01000000999",
                         debt_balance=Decimal("100.00"))
            db.add(c)
            db.commit()
            cls.customer_id = c.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        with SessionLocal() as db:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h,
                            json={"counted_cash": 0, "difference_reason": "cleanup", "notes": "",
                                  "close_reason": "cleanup between cases"})

    def test_a_cash_payment_with_no_drawer_asks_for_a_shift_in_the_payments_words(self):
        with SessionLocal() as db:
            before = float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance)
        r = self.c.post(f"/api/customers/{self.customer_id}/payments", headers=self.h,
                        json={"branch_id": 1, "amount": 10, "method": "cash"})
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "shift_required")
        self.assertNotIn("recording a sale", body["detail"], "the sale's sentence is not the payment's")
        self.assertIn("payment", body["detail"].lower())
        self.assertIn("الدرج", body["detail"], "the till reads it in Arabic")
        # nothing was taken: the debt is untouched
        with SessionLocal() as db:
            self.assertEqual(float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance),
                             before, "nothing was taken: the debt did not move")

    def test_a_cash_payment_from_an_open_drawer_still_goes_through(self):
        reg = self.c.post("/api/registers", headers=self.h, json={"branch_id": 1, "name": "PayDrawer"}).json()["id"]
        opened = self.c.post("/api/shifts/open", headers=self.h,
                             json={"branch_id": 1, "opening_cash": 0, "register_id": reg})
        self.assertEqual(opened.status_code, 200, opened.text)
        r = self.c.post(f"/api/customers/{self.customer_id}/payments", headers=self.h,
                        json={"branch_id": 1, "amount": 25, "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["debt_balance"], 75.0)  # 100.00 owed, 25.00 paid
