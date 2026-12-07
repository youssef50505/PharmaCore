"""A return against an invoice never ignores the refund method the client asked for. Issue #1489.

`SaleReturnCreate` had no `refund_method`, so a client sending "cash" for a credit invoice got a 200 and a cancelled
debt, with no trace that its instruction was dropped. The method follows the invoice; a request for another one is
refused with its own code and an Arabic message, before anything is written."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retmethod_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnMethodNotIgnoredTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 100.0
            cls.med_id = med.id
            db.commit()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})
        cls.cust = cls.c.post("/api/customers", headers=cls.admin, json={"name_en": "Meth", "phone": "01200001489", "address": "12 Nile Street"}).json()["id"]

    def sell(self, method, paid, qty=1, **extra):
        r = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": method, "amount_paid": paid, "customer_id": self.cust,
            "items": [{"medicine_id": self.med_id, "quantity": qty}], **extra})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ret(self, sale, **extra):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "qc", **extra})

    def returns_of(self, sale):
        with SessionLocal() as db:
            return db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count()

    def debt(self):
        with SessionLocal() as db:
            return float(db.get(Customer, self.cust).debt_balance or 0)

    def test_cash_asked_for_on_a_credit_invoice_is_refused_and_the_debt_stays(self):
        sale = self.sell("credit", 0)
        owed = self.debt()
        r = self.ret(sale, refund_method="cash")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "return_method_not_honoured")
        self.assertRegex(r.json()["detail"], "[\u0600-\u06FF]")
        self.assertEqual(self.returns_of(sale), 0)
        self.assertEqual(self.debt(), owed)

    def test_the_method_the_invoice_will_use_is_accepted(self):
        sale = self.sell("credit", 0)
        r = self.ret(sale, refund_method="credit")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["refund_method"], "credit")

    def test_a_cash_invoice_refuses_card_and_accepts_cash(self):
        sale = self.sell("cash", 1000, qty=2)
        self.assertEqual(self.ret(sale, refund_method="card").status_code, 400)
        self.assertEqual(self.returns_of(sale), 0)
        ok = self.ret(sale, refund_method="cash")
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_a_split_invoice_accepts_a_rail_it_was_paid_on_and_refuses_another(self):
        sale = self.sell("cash", 0, qty=2, payments=[{"method": "cash", "amount": 50}, {"method": "card", "amount": 150}])
        self.assertEqual(self.ret(sale, refund_method="wallet").status_code, 400)
        self.assertEqual(self.ret(sale, refund_method="card").status_code, 200)

    def test_no_method_asked_behaves_as_before(self):
        sale = self.sell("cash", 1000)
        self.assertEqual(self.ret(sale).status_code, 200)

    def cash(self):
        """What the drawer holds according to the ledger for today."""
        from app.core.clock import today
        day = today().isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.admin).json()
        return float({a["code"]: a for a in tb["accounts"]}.get("1000", {}).get("balance", 0))

    def test_a_cash_refund_pays_the_customer_out_of_the_drawer(self):
        """#1489: the cash the cashier asked for has to leave the drawer, and the customer has to get it."""
        sale = self.sell("cash", 1000)
        total = float(sale["total_amount"])
        before = self.cash()
        r = self.ret(sale, refund_method="cash")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["refund_method"], "cash")
        # the drawer is lighter by exactly what the customer was handed back
        self.assertAlmostEqual(self.cash(), before - total, places=2)
        self.assertEqual(self.debt(), 0.0)  # a cash sale leaves no debt behind, refunded or not

    def test_zz_a_cash_refund_with_no_drawer_is_refused_with_the_reason(self):
        """With no drawer open the cash cannot leave, so the return is refused and nothing moves - the cashier decides."""
        sale = self.sell("cash", 1000)
        with SessionLocal() as db:
            open_shifts = db.query(Shift).filter(Shift.status == "open").all()
            for sh in open_shifts:
                self.c.post(f"/api/shifts/{sh.id}/close", headers=self.pharm,
                            json={"counted_cash": 500, "difference_reason": "closing for the test"})
        before, owed = self.cash(), self.debt()  # measured after the close: closing itself books its difference
        r = self.ret(sale, refund_method="cash")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_required")
        self.assertRegex(r.json()["detail"], "[\u0600-\u06FF]")  # the reason is in Arabic
        self.assertEqual(self.returns_of(sale), 0)  # nothing was written
        self.assertEqual(self.cash(), before)
        self.assertEqual(self.debt(), owed)
        # leave a drawer open again for whatever runs after this file
        regs = self.c.get("/api/registers", headers=self.admin, params={"branch_id": 1}).json()
        self.c.post("/api/shifts/open", headers=self.pharm,
                    json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})


if __name__ == "__main__":
    unittest.main()
