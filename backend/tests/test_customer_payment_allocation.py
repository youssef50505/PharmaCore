"""A payment is booked against the branch that owns the invoice it paid (#2006).

Before this, `record_payment` lowered the customer's debt and stored the branch that took the money, and nothing
recorded which invoice the money settled. The ledger credits a branch's receivable by filtering payments on that
branch, so a payment taken in branch 2 against branch 1's invoice credited branch 2's receivable and left branch 1
carrying a debt that had been paid: the QC measured 228.00 + 242.00 where the truth was 128.00 + 342.00. The shop's
totals were right, which is why nothing ever flagged it.

The payment now records its allocation, oldest invoice first, and the ledger books two legs when the branches differ:
cash in the branch that collected it, the receivable down in the branch that owns the invoice, and 1150 carrying the
difference so each branch's page balances on its own and the shop's 1150 nets to zero.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payalloc_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting, User  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerPaymentAllocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            first = db.query(Branch).order_by(Branch.id).first()
            second = Branch(name_en="Second", name_ar="الفرع التاني", code="B2", is_main=False)
            db.add(second)
            db.flush()
            cls.b1, cls.b2 = first.id, second.id
            med = Medicine(name_en="CREDIT-ITEM", name_ar="صنف آجل", barcode="PA-1", purchase_price=10,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            cls.med_id = med.id
            for b in (cls.b1, cls.b2):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=b, batch_number=f"PA-B{b}", quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=10,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.add(User(username="second_branch", full_name_en="Second", full_name_ar="تاني",
                        password_hash=hash_password("pw12345678"), role="pharmacist", branch_id=cls.b2, is_active=True))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "0"
            else:
                db.add(SystemSetting(key="tax_rate", value="0"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.b1, "opening_cash": 0}).status_code == 200
        r2 = cls.c.post("/api/auth/login", json={"username": "second_branch", "password": "pw12345678"})
        cls.h2 = {"Authorization": f"Bearer {r2.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h2, json={"branch_id": cls.b2, "opening_cash": 0}).status_code == 200
        cu = cls.c.post("/api/customers", headers=cls.h, json={"name_en": "Credit Customer", "phone": "01200007777", "address": "12 Nile Street"})
        assert cu.status_code == 200, cu.text
        cls.customer = cu.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _credit_sale(self, branch_id, qty):
        r = self.c.post("/api/sales", headers=self.h2 if branch_id == self.b2 else self.h, json={
            "branch_id": branch_id, "customer_id": self.customer, "payment_method": "credit",
            "amount_paid": 0, "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json().get("sale", r.json())

    def _pay(self, branch_id, amount, method="cash"):
        r = self.c.post(f"/api/customers/{self.customer}/payments", headers=self.h2 if branch_id == self.b2 else self.h,
                        json={"branch_id": branch_id, "amount": amount, "method": method})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _book(self, branch_id=None):
        today = clock.today()
        entries = ledger.journal(SessionLocal(), today - timedelta(days=1), today, branch_id)
        tb = ledger.trial_balance(entries)
        return {row["code"]: Decimal(str(row["balance"])) for row in tb["accounts"]}, tb["balanced"]

    def test_a_payment_in_one_branch_settles_the_other_branchs_invoice(self):
        # snapshots first, then every figure below is a movement rather than a level: the other test in this file
        # leaves an open receivable behind when it runs first, and a level would make this test order-dependent (#1723)
        base_b1, _ = self._book(self.b1)
        base_b2, _ = self._book(self.b2)
        base_shop, _ = self._book(None)
        # branch 1 sells 300.00 on credit, branch 2 sells 200.00: the customer owes 500.00
        self._credit_sale(self.b1, 3)
        self._credit_sale(self.b2, 2)
        before_b1, _ = self._book(self.b1)
        before_b2, _ = self._book(self.b2)
        self.assertEqual(before_b1.get("1100", Decimal("0")) - base_b1.get("1100", Decimal("0")), Decimal("300.00"))
        self.assertEqual(before_b2.get("1100", Decimal("0")) - base_b2.get("1100", Decimal("0")), Decimal("200.00"))

        # 100.00 paid in branch 2, against the oldest invoice, which is branch 1's
        self._pay(self.b2, 100)

        after_b1, ok1 = self._book(self.b1)
        after_b2, ok2 = self._book(self.b2)
        self.assertEqual(after_b1["1100"] - base_b1.get("1100", Decimal("0")), Decimal("200.00"),
                         "branch 1's receivable drops by the 100.00 that paid its invoice")
        self.assertEqual(after_b2["1100"] - base_b2.get("1100", Decimal("0")), Decimal("200.00"),
                         "branch 2's receivable is untouched: its invoice was not paid")
        self.assertEqual(after_b1["1150"] - base_b1.get("1150", Decimal("0")), Decimal("100.00"),
                         "branch 1 is owed 100.00 by branch 2")
        self.assertEqual(after_b2["1150"] - base_b2.get("1150", Decimal("0")), Decimal("-100.00"),
                         "branch 2 collected money that belongs to branch 1")
        self.assertTrue(ok1 and ok2, "each branch's page still balances on its own")

        shop, ok_shop = self._book(None)
        self.assertEqual(shop.get("1150", Decimal("0.00")) - base_shop.get("1150", Decimal("0.00")), Decimal("0.00"),
                         "the clearing account is not needed across the shop: the two legs cancel")
        self.assertEqual(shop["1100"] - base_shop.get("1100", Decimal("0")), Decimal("400.00"),
                         "the shop's receivable is 500.00 of sales less the 100.00 collected")
        self.assertTrue(ok_shop)

    def test_a_payment_in_the_invoices_own_branch_needs_no_clearing(self):
        # its own invoice: run alone, this test had no debt to pay and got 400 payment_exceeds_debt (#1723)
        self._credit_sale(self.b1, 1)
        before, _ = self._book(self.b1)
        self._pay(self.b1, 50, method="cash")
        after, ok = self._book(self.b1)
        self.assertTrue(ok)
        self.assertEqual(after.get("1150", Decimal("0")) - before.get("1150", Decimal("0")), Decimal("0.00"),
                         "same branch: cash and receivable in one entry, no inter-branch leg")
        self.assertEqual(after["1100"] - before["1100"], Decimal("-50.00"))
