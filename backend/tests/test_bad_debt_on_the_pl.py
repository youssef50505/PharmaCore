"""A written-off customer debt is a loss on the profit and loss, not a silent drop of a receivable (issue #1484).

Measured, not read: a credit sale, a part payment, then a write-off of what is left, and the P&L and the trial balance
checked before and after. A shop that writes off 50,000 a year and shows it nowhere shows a profit it never made.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_baddebt_pl_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'baddebt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BadDebtOnTheProfitAndLoss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            c = Customer(name_en="Written Off", name_ar="مشطوب", phone="01000000066", debt_balance=0.0)
            db.add(c)
            db.commit()
            cls.cid = c.id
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

    def pl(self):
        d = self.c.get(f"/api/reports/profit-loss?month={clock.today().isoformat()[:7]}", headers=self.h).json()
        return d, {e["category"]: e["amount"] for e in d["expenses"]}

    def tb(self):
        day = clock.today().isoformat()
        rows = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h).json()["accounts"]
        return {r["code"]: r["balance"] for r in rows}

    def debt(self):
        db = SessionLocal()
        try:
            return float(db.query(Customer).filter(Customer.id == self.cid).first().debt_balance or 0)
        finally:
            db.close()

    def test_the_write_off_reaches_the_pl_on_6110_and_credits_the_receivable(self):
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": self.cid, "payment_method": "credit",
            "items": [{"medicine_id": self.med, "quantity": 1}], "amount_paid": 0}).json()
        bill = sale["total_amount"]
        pay = self.c.post(f"/api/customers/{self.cid}/payments", headers=self.h, json={"amount": 30, "method": "cash", "branch_id": 1})
        self.assertEqual(pay.status_code, 200, pay.text)
        left = round(self.debt(), 2)
        self.assertEqual(left, round(bill - 30, 2))  # the arithmetic by hand: what is owed after the part payment

        before_pl, before_cats = self.pl()
        before_tb = self.tb()
        w = self.c.post(f"/api/customers/{self.cid}/write-off", headers=self.h,
                        json={"amount": left, "reason": "customer cannot pay, owner approved"})
        self.assertEqual(w.status_code, 200, w.text)
        self.assertEqual(self.debt(), 0.0)
        after_pl, after_cats = self.pl()
        after_tb = self.tb()

        # the profit and loss carries it as its own expense line, and the net falls by exactly what was given up
        self.assertEqual(round(after_cats.get("bad_debt", 0) - before_cats.get("bad_debt", 0), 2), left)
        self.assertEqual(round(after_pl["total_expenses"] - before_pl["total_expenses"], 2), left)
        self.assertEqual(round(after_pl["net_profit"] - before_pl["net_profit"], 2), -left)
        self.assertEqual(after_pl["revenue"], before_pl["revenue"])  # a write-off is not a sale and not a refund

        # the ledger: the receivable goes to zero, the loss lands on 6110, and no money account moves
        self.assertEqual(round(before_tb.get("1100", 0) - after_tb.get("1100", 0), 2), left)
        self.assertEqual(after_tb.get("1100", 0), 0.0)
        self.assertEqual(round(after_tb.get("6110", 0) - before_tb.get("6110", 0), 2), left)
        self.assertEqual(after_tb.get("1000"), before_tb.get("1000"))
        self.assertEqual(after_tb.get("1010"), before_tb.get("1010"))

    def test_the_printed_pl_names_the_write_off_in_both_languages(self):
        # its own customer, so this test does not depend on the other one having run first
        cu = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": "Printed Off", "name_ar": "مشطوب مطبوع", "phone": "01000000067", "address": "12 Nile Street"}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cu, "payment_method": "credit",
            "items": [{"medicine_id": self.med, "quantity": 1}], "amount_paid": 0}).json()
        w = self.c.post(f"/api/customers/{cu}/write-off", headers=self.h,
                        json={"amount": sale["total_amount"], "reason": "customer cannot pay, owner approved"})
        self.assertEqual(w.status_code, 200, w.text)
        month = clock.today().isoformat()[:7]
        ar = self.c.get(f"/api/reports/profit-loss/export?fmt=xlsx&month={month}&lang=ar", headers=self.h)
        self.assertEqual(ar.status_code, 200, ar.text)
        ar_rows = list(load_workbook(io.BytesIO(ar.content)).active.iter_rows(values_only=True))
        self.assertTrue(any("ديون معدومة" in str(c) for row in ar_rows for c in row if c is not None),
                        "the Arabic sheet does not name the write-off line")
        self.assertFalse(any(str(c).strip() == "bad_debt" for row in ar_rows for c in row if c is not None),
                         "the Arabic sheet prints the raw category key")
        en = self.c.get(f"/api/reports/profit-loss/export?fmt=xlsx&month={month}&lang=en", headers=self.h)
        en_rows = list(load_workbook(io.BytesIO(en.content)).active.iter_rows(values_only=True))
        self.assertTrue(any("Bad debt written off" in str(c) for row in en_rows for c in row if c is not None),
                        "the English sheet does not name the write-off line")


if __name__ == "__main__":
    unittest.main()
