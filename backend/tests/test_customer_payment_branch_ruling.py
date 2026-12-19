"""The owner's ruling on cross-branch customer debt, pinned to the piastre (#2006, #2042).

The rule: an installment is taken off the customer's OLDEST credit invoice, whichever branch sold it, and when the
branch that collected the money is not the branch that owns the invoice, the difference goes to 1150 as an
inter-branch current account. The collecting branch must not read a negative balance and the selling branch must not
keep showing a customer who has paid.

The ruled example: 300.00 owed to branch B (older) and 400.00 to branch A, 200.25 paid in branch A.
    branch B receivable 300.00 -> 99.75      branch A receivable 400.00 (untouched)
    1150: branch A -200.25 (it holds B's money)   branch B +200.25 (A owes it)   shop-wide 0.00
No 100/100 split: one allocation row, on B, for the whole 200.25.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchruling_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'br.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, Customer, CustomerPaymentAllocation, Medicine, MedicineBatch, Sale,  # noqa: E402
                        Shift, ShiftMember, SystemSetting, User)
from app.modules.customers.account_service import _open_invoices  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerPaymentBranchRulingTests(unittest.TestCase):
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
            second = Branch(name_en="Branch A", name_ar="الفرع أ", code="BRA", is_main=False)
            db.add(second)
            db.flush()
            cls.b_sell, cls.b_collect = first.id, second.id   # B sells the older invoice, A collects
            med = Medicine(name_en="RULING-ITEM", name_ar="صنف القرار", barcode="BR-1", purchase_price=10,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            cls.med_id = med.id
            for b in (cls.b_sell, cls.b_collect):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=b, batch_number=f"BR-B{b}", quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=10,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.add(User(username="branch_a", full_name_en="Branch A", full_name_ar="الفرع أ",
                        password_hash=hash_password("pw12345678"), role="pharmacist",
                        branch_id=cls.b_collect, is_active=True))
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
        cls.h_sell = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h_sell,
                          json={"branch_id": cls.b_sell, "opening_cash": 0}).status_code == 200
        r2 = cls.c.post("/api/auth/login", json={"username": "branch_a", "password": "pw12345678"})
        cls.h_collect = {"Authorization": f"Bearer {r2.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h_collect,
                          json={"branch_id": cls.b_collect, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # ---- helpers -------------------------------------------------------------------------------------------------
    def _customer(self, name, phone):
        r = self.c.post("/api/customers", headers=self.h_sell,
                        json={"name_en": name, "phone": phone, "address": "3 Market Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _credit_sale(self, branch_id, customer_id, qty, days_ago):
        headers = self.h_collect if branch_id == self.b_collect else self.h_sell
        r = self.c.post("/api/sales", headers=headers, json={
            "branch_id": branch_id, "customer_id": customer_id, "payment_method": "credit",
            "amount_paid": 0, "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json().get("sale", r.json())
        if days_ago:
            with SessionLocal() as db:  # the invoice is as old as the ruling says it is
                db.get(Sale, sale["id"]).created_at = clock.now() - timedelta(days=days_ago)
                db.commit()
        return sale["id"]

    def _pay(self, branch_id, customer_id, amount):
        headers = self.h_collect if branch_id == self.b_collect else self.h_sell
        r = self.c.post(f"/api/customers/{customer_id}/payments", headers=headers,
                        json={"branch_id": branch_id, "amount": amount, "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _book(self, branch_id):
        today = clock.today()
        entries = ledger.journal(SessionLocal(), today - timedelta(days=7), today, branch_id)
        tb = ledger.trial_balance(entries)
        return {row["code"]: Decimal(str(row["balance"])) for row in tb["accounts"]}, tb["balanced"]

    def _allocations(self, customer_id):
        with SessionLocal() as db:
            rows = (db.query(CustomerPaymentAllocation, Sale)
                    .join(Sale, Sale.id == CustomerPaymentAllocation.sale_id)
                    .filter(CustomerPaymentAllocation.payment_id.in_(
                        db.query(CustomerPaymentAllocation.payment_id)
                        .join(Sale, Sale.id == CustomerPaymentAllocation.sale_id)
                        .filter(Sale.customer_id == customer_id)))
                    .order_by(Sale.created_at, Sale.id).all())
            return [(sale.id, sale.branch_id, Decimal(str(a.amount))) for a, sale in rows]

    def _open(self, customer_id):
        with SessionLocal() as db:
            return [(sale.id, sale.branch_id, Decimal(str(open_amount)))
                    for sale, open_amount in _open_invoices(db, customer_id)]

    # ---- the ruled example ---------------------------------------------------------------------------------------
    def test_the_oldest_invoice_takes_the_payment_and_the_clearing_account_carries_the_difference(self):
        cust = self._customer("Ruling Customer", "01200008881")
        # snapshots first, so every figure below is a movement this test caused rather than a level another test left
        base_sell, _ = self._book(self.b_sell)
        base_collect, _ = self._book(self.b_collect)
        base_shop, _ = self._book(None)
        older = self._credit_sale(self.b_sell, cust, 3, days_ago=3)     # 300.00, the older invoice
        newer = self._credit_sale(self.b_collect, cust, 4, days_ago=1)  # 400.00, in the collecting branch

        paid = self._pay(self.b_collect, cust, "200.25")
        self.assertEqual(Decimal(str(paid["debt_balance"])), Decimal("499.75"), "700.00 owed less 200.25 paid")

        # one allocation row, on the OLDER invoice, for the whole amount: no 100/100 split
        self.assertEqual(self._allocations(cust), [(older, self.b_sell, Decimal("200.25"))])

        # what each invoice still asks for
        self.assertEqual(self._open(cust), [(older, self.b_sell, Decimal("99.75")),
                                            (newer, self.b_collect, Decimal("400.00"))])

        # branch books: the selling branch's receivable falls by what was paid; the collecting branch is untouched
        sell, ok_sell = self._book(self.b_sell)
        collect, ok_collect = self._book(self.b_collect)
        self.assertEqual(sell["1100"] - base_sell.get("1100", Decimal("0")), Decimal("99.75"),
                         "branch B: 300.00 sold, 200.25 paid, 99.75 still owed")
        self.assertEqual(collect["1100"] - base_collect.get("1100", Decimal("0")), Decimal("400.00"),
                         "branch A: its own 400.00 invoice is untouched by the payment")
        self.assertEqual(sell["1150"] - base_sell.get("1150", Decimal("0")), Decimal("200.25"),
                         "branch B is owed 200.25 by branch A")
        self.assertEqual(collect["1150"] - base_collect.get("1150", Decimal("0")), Decimal("-200.25"),
                         "branch A holds 200.25 that belongs to branch B, never a negative receivable")
        self.assertTrue(ok_sell and ok_collect, "each branch balances on its own")

        shop, ok_shop = self._book(None)
        self.assertEqual(shop.get("1150", Decimal("0")) - base_shop.get("1150", Decimal("0")), Decimal("0.00"),
                         "the inter-branch account is not a shop-wide balance: the two legs cancel")
        self.assertEqual(shop["1100"] - base_shop.get("1100", Decimal("0")), Decimal("499.75"),
                         "the shop's receivable is the 700.00 sold less the 200.25 collected")
        self.assertTrue(ok_shop)

    def test_all_the_invoices_in_one_branch_need_no_inter_branch_entry(self):
        cust = self._customer("One Branch Customer", "01200008882")
        base_collect, _ = self._book(self.b_collect)
        base_sell, _ = self._book(self.b_sell)
        base_shop, _ = self._book(None)
        older = self._credit_sale(self.b_collect, cust, 2, days_ago=3)    # 200.00
        newer = self._credit_sale(self.b_collect, cust, 3, days_ago=1)    # 300.00, same branch

        paid = self._pay(self.b_collect, cust, "350.00")
        self.assertEqual(Decimal(str(paid["debt_balance"])), Decimal("150.00"))

        # oldest first, the remainder carried to the newer invoice
        self.assertEqual(self._allocations(cust), [(older, self.b_collect, Decimal("200.00")),
                                                   (newer, self.b_collect, Decimal("150.00"))])
        self.assertEqual(self._open(cust), [(newer, self.b_collect, Decimal("150.00"))])

        collect, ok = self._book(self.b_collect)
        sell, ok_sell = self._book(self.b_sell)
        shop, ok_shop = self._book(None)
        self.assertEqual(collect["1100"] - base_collect.get("1100", Decimal("0")), Decimal("150.00"),
                         "500.00 sold in this branch, 350.00 collected, 150.00 still owed")
        self.assertEqual(collect.get("1150", Decimal("0")) - base_collect.get("1150", Decimal("0")), Decimal("0.00"),
                         "one branch: cash and receivable in one entry, no clearing leg")
        self.assertEqual(sell.get("1150", Decimal("0")) - base_sell.get("1150", Decimal("0")), Decimal("0.00"))
        self.assertEqual(shop.get("1150", Decimal("0")) - base_shop.get("1150", Decimal("0")), Decimal("0.00"))
        self.assertTrue(ok and ok_sell and ok_shop)


if __name__ == "__main__":
    unittest.main()
