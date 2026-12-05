"""Cash paid to a supplier with no drawer open is money out of a till that nobody counted.

A cash supplier payment may be recorded without a drawer (`open_drawer_or_none`: a tag is a bonus, never a new
refusal). The drawer side already knows that such a row belongs to no drawer, so no till is charged for it. The
day's closing subtracted it from the day's recorded cash and said nothing, so a day where 120 EGP left a till
uncounted still reported `balanced: true` - while the same amount recorded as an expense reported
`cash_expenses_outside_shifts` and left the day unbalanced. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_supcash_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Sale, SaleReturn,  # noqa: E402
                         Shift, ShiftMember, Supplier, SupplierPayment)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DailyClosingSupplierCashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # the seeded day leaves cash outside every shift; this class needs a day that starts clean so
            # `balanced` is a real statement about what happens in the test
            yesterday = clock.now() - timedelta(days=1)
            db.query(Sale).update({Sale.created_at: yesterday}, synchronize_session=False)
            db.query(SaleReturn).update({SaleReturn.created_at: yesterday}, synchronize_session=False)
            db.query(Expense).update({Expense.created_at: yesterday}, synchronize_session=False)
            db.query(SupplierPayment).update({SupplierPayment.paid_at: yesterday}, synchronize_session=False)
            db.query(CustomerPayment).update({CustomerPayment.created_at: yesterday}, synchronize_session=False)
            db.query(ClaimSettlement).update({ClaimSettlement.created_at: yesterday}, synchronize_session=False)
            db.query(DeliveryRemittance).update({DeliveryRemittance.created_at: yesterday}, synchronize_session=False)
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # a failed case must not leave a drawer open for the next one: each case starts from closed tills
        db = SessionLocal()
        try:
            open_ids = [sh.id for sh in db.query(Shift).filter(Shift.status == "open").all()]
        finally:
            db.close()
        for sid in open_ids:
            self.close_at_expected(sid)

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def open_drawer(self, headers, register_name=None, opening=100):
        regs = self.c.get("/api/registers", headers=self.admin, params={"branch_id": 1}).json()
        register_id = regs[0]["id"]
        if register_name:
            r = self.c.post("/api/registers", headers=self.admin, json={"branch_id": 1, "name": register_name})
            self.assertEqual(r.status_code, 200, r.text)
            register_id = r.json()["id"]
        r = self.c.post("/api/shifts/open", headers=headers,
                        json={"branch_id": 1, "register_id": register_id, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def expected_cash(self, shift_id):
        db = SessionLocal()
        try:
            return Decimal(str(shift_figures(db, db.get(Shift, shift_id))["expected_cash"]))
        finally:
            db.close()

    def close_at_expected(self, shift_id):
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.admin,
                        json={"counted_cash": float(self.expected_cash(shift_id)), "difference_reason": "counted",
                              "close_reason": "the owner counted the till"})
        self.assertEqual(r.status_code, 200, r.text)

    def pay_supplier(self, amount, branch_id=1):
        r = self.c.post("/api/suppliers/payments", headers=self.admin,
                        json={"supplier_id": self.supplier_id, "amount": float(amount), "payment_method": "cash",
                              "branch_id": branch_id, "reference_no": "test"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_cash_paid_to_a_supplier_with_no_drawer_open_leaves_the_day_unbalanced(self):
        shift = self.open_drawer(self.pharm, register_name="Supplier Cash A")
        self.close_at_expected(shift)
        before = self.closing()["reconciliation"]
        self.assertTrue(before["balanced"], before)

        self.pay_supplier(120)

        after = self.closing()["reconciliation"]
        self.assertEqual(Decimal(str(after["net_cash_recorded"])), Decimal("-120.00"),
                         "the day's recorded cash already knows the money left")
        self.assertFalse(after["balanced"],
                         "the day claims to balance while cash was recorded against no drawer at all")
        self.assertEqual(Decimal(str(after["cash_supplier_payments_outside_shifts"])), Decimal("120.00"),
                         "cash paid to a supplier that no drawer counted is not reported as cash outside the drawers")

    def test_b_the_only_open_drawer_carries_the_supplier_payment(self):
        shift = self.open_drawer(self.pharm, register_name="Supplier Cash B", opening=500)
        before = self.expected_cash(shift)
        before_out = self.closing()["reconciliation"]["cash_supplier_payments_outside_shifts"]
        self.pay_supplier(120)
        self.assertEqual(before - self.expected_cash(shift), Decimal("120.00"),
                         "the only open drawer must carry the cash it paid out")
        self.assertEqual(self.closing()["reconciliation"]["cash_supplier_payments_outside_shifts"], before_out)
        self.close_at_expected(shift)

    def test_c_two_drawers_open_an_untagged_supplier_payment_is_cash_outside(self):
        a = self.open_drawer(self.pharm, register_name="Supplier Cash C1", opening=500)
        b = self.open_drawer(self.cash, register_name="Supplier Cash C2", opening=500)
        before = {sid: self.expected_cash(sid) for sid in (a, b)}
        before_out = Decimal(str(self.closing()["reconciliation"]["cash_supplier_payments_outside_shifts"]))
        self.pay_supplier(120)  # the admin is in neither drawer, so the row names none
        for sid in (a, b):
            self.assertEqual(self.expected_cash(sid), before[sid], f"drawer {sid} was charged for a payment it never made")
        self.assertEqual(Decimal(str(self.closing()["reconciliation"]["cash_supplier_payments_outside_shifts"])) - before_out,
                         Decimal("120.00"), "a supplier payment no drawer can own is not reported as cash outside the drawers")
        self.close_at_expected(a)
        self.close_at_expected(b)


if __name__ == "__main__":
    unittest.main()
