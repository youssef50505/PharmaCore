"""One hard day, every cash path, two drawers: the day must balance and the books must reconcile.

This is the check a launch needs and a single fix cannot give: after a day of cash, card, split, credit, insured and
wallet sales, a cash expense, a supplier paid in cash, a customer paying off debt in cash, a company paying its claims
into a drawer, a partial return and a whole refund - with every drawer closed at its expected cash - the day sheet
must say it balances, the cash it recorded must be exactly the cash the drawers gained, nothing may sit outside a
drawer, and the ledger must still agree with the customers, the suppliers and the insurers it is checked against.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dayint_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Medicine, Sale,  # noqa: E402
                        SaleReturn, Shift, ShiftMember, Supplier, SupplierPayment)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DayIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # the seeded day already leaves cash outside every shift; this test needs a day that starts clean
            yesterday = clock.now() - timedelta(days=1)
            for model, col in ((Sale, Sale.created_at), (SaleReturn, SaleReturn.created_at), (Expense, Expense.created_at),
                               (SupplierPayment, SupplierPayment.paid_at), (CustomerPayment, CustomerPayment.created_at),
                               (ClaimSettlement, ClaimSettlement.created_at), (DeliveryRemittance, DeliveryRemittance.created_at)):
                db.query(model).update({col: yesterday}, synchronize_session=False)
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            sup = db.query(Supplier).first()
            sup.balance_due = 5000.0
            cls.supplier_id = sup.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        cls.cash = login(cls.c, "cashier", "cash123")
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        r = cls.c.post("/api/registers", headers=cls.admin, json={"branch_id": 1, "name": "Second Window"})
        assert r.status_code == 200, r.text
        cls.drawer_a = cls.c.post("/api/shifts/open", headers=cls.pharm,
                                  json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500}).json()["id"]
        cls.drawer_b = cls.c.post("/api/shifts/open", headers=cls.cash,
                                  json={"branch_id": 1, "register_id": r.json()["id"], "opening_cash": 300}).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def expected(self, shift_id):
        db = SessionLocal()
        try:
            return Decimal(str(shift_figures(db, db.get(Shift, shift_id))["expected_cash"]))
        finally:
            db.close()

    def opening(self, shift_id):
        db = SessionLocal()
        try:
            return Decimal(str(db.get(Shift, shift_id).opening_cash))
        finally:
            db.close()

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def reconciliation(self):
        r = self.c.get("/api/ledger/reconciliation", headers=self.admin, params={"as_of": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sell(self, headers, qty, method="cash", paid=None, **extra):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": float(self.price * qty if paid is None else paid),
                "items": [{"medicine_id": self.med_id, "quantity": qty}], **extra}
        r = self.c.post("/api/sales", headers=headers, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_hard_day_balances_and_the_books_still_reconcile(self):
        before = self.reconciliation()

        # sales across every rail
        cash_sale = self.sell(self.pharm, 2)                                     # cash into drawer A
        self.sell(self.cash, 1, method="card", paid=self.price)                  # card into drawer B
        split = {"payments": [{"method": "cash", "amount": 40}, {"method": "card", "amount": float(self.price * 2 - 40)}]}
        self.sell(self.cash, 2, paid=self.price * 2, **split)                    # split tender at drawer B
        cust = self.c.post("/api/customers", headers=self.admin,
                           json={"name_en": "Day Cust", "phone": "01200099444", "address": "12 Nile Street"}).json()
        self.sell(self.pharm, 3, method="credit", paid=50, customer_id=cust["id"])  # 50 down, rest on account
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "Day Co", "default_coverage_pct": 50}).json()
        pol = self.c.post(f"/api/customers/{cust['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "D1", "coverage_pct": 50}).json()
        insured_total = self.price * 2
        self.sell(self.pharm, 2, paid=insured_total / 2, customer_id=cust["id"], insurance_policy_id=pol["id"])
        wallet_total = self.price
        self.sell(self.cash, 1, method="wallet", paid=wallet_total + (wallet_total * Decimal("0.01")).quantize(Decimal("0.01")))

        # a partial return and a whole refund
        r = self.c.post(f"/api/sales/{cash_sale['id']}/returns", headers=self.pharm, json={
            "items": [{"sale_item_id": cash_sale["items"][0]["id"], "quantity": 1}], "reason": "one box back"})
        self.assertEqual(r.status_code, 200, r.text)
        listed = self.c.get("/api/sales", headers=self.admin, params={"branch_id": 1, "limit": 20}).json()
        rows = listed if isinstance(listed, list) else listed.get("sales", listed.get("items", []))
        card_sale_id = [s for s in rows if s.get("payment_method") == "card"][0]["id"]
        r = self.c.post(f"/api/sales/{card_sale_id}/refund", headers=self.pharm)
        self.assertEqual(r.status_code, 200, r.text)

        # the second window counts and closes; from here one drawer is open, so office money is tagged to it
        gain_b = self.expected(self.drawer_b) - self.opening(self.drawer_b)
        r = self.c.post(f"/api/shifts/{self.drawer_b}/close", headers=self.admin,
                        json={"counted_cash": float(self.expected(self.drawer_b)), "difference_reason": "counted",
                              "close_reason": "the owner counted the till"})
        self.assertEqual(r.status_code, 200, r.text)

        r = self.c.post("/api/finance/expenses", headers=self.admin, json={
            "branch_id": 1, "category": "other", "description": "cleaning", "amount": 40.0, "payment_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/suppliers/payments", headers=self.admin, json={
            "supplier_id": self.supplier_id, "amount": 70.0, "payment_method": "cash", "branch_id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/customers/{cust['id']}/payments", headers=self.admin, json={
            "branch_id": 1, "amount": 100.0, "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        claim = self.c.get(f"/api/insurance/companies/{co['id']}/statement", headers=self.admin)
        self.assertEqual(claim.status_code, 200, claim.text)
        outstanding = Decimal(str(claim.json()["totals"]["outstanding"]))
        self.assertGreater(outstanding, 0)
        r = self.c.post(f"/api/insurance/companies/{co['id']}/settlements", headers=self.admin, json={
            "amount": float(outstanding), "method": "cash", "branch_id": 1, "shift_id": self.drawer_a})
        self.assertEqual(r.status_code, 200, r.text)

        # the first window counts and closes at what it should hold
        gain = gain_b + self.expected(self.drawer_a) - self.opening(self.drawer_a)
        r = self.c.post(f"/api/shifts/{self.drawer_a}/close", headers=self.admin,
                        json={"counted_cash": float(self.expected(self.drawer_a)), "difference_reason": "counted",
                              "close_reason": "the owner counted the till"})
        self.assertEqual(r.status_code, 200, r.text)

        d = self.closing()
        rec = d["reconciliation"]
        self.assertGreater(Decimal(str(d["sales"]["gross"])), Decimal("0.00"), "the day recorded no sales")
        self.assertEqual(len(d["shifts"]), 2, d["shifts"])
        self.assertTrue(all(sh["status"] == "closed" for sh in d["shifts"]), d["shifts"])
        self.assertTrue(rec["balanced"], rec)
        self.assertEqual(Decimal(str(rec["cash_sales_outside_shifts"])), Decimal("0.00"), rec)
        self.assertEqual(Decimal(str(rec["cash_expenses_outside_shifts"])), Decimal("0.00"), rec)
        self.assertEqual(Decimal(str(rec["cash_supplier_payments_outside_shifts"])), Decimal("0.00"), rec)
        self.assertEqual(Decimal(str(rec["unexplained_variance"])), Decimal("0.00"), rec)
        self.assertEqual(Decimal(str(rec["net_cash_recorded"])), gain,
                         "the cash the day recorded is not the cash the drawers gained")

        after = self.reconciliation()
        for side in ("receivables", "payables", "insurance"):
            self.assertEqual(Decimal(str(after[side]["difference"])), Decimal(str(before[side]["difference"])),
                             f"the {side} reconciliation drifted over the day: {before[side]} -> {after[side]}")
        self.assertTrue(after["balance_sheet_balanced"])


if __name__ == "__main__":
    unittest.main()
