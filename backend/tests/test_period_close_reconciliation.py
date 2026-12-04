"""Month-end close under real conditions: a worked month (cash and credit sales, an expense, a
purchase receipt and supplier payment, a shift closed short with a written reason, the payroll
month locked) is closed, and the close must freeze exactly the live books:

  1. the frozen close summary equals the live trial balance for the month, before and after,
  2. a late expense into the closed month is refused (409 period_closed),
  3. an advance dated into the locked payroll month is refused,
  4. closing while a shift is still open is refused and names the shift,
  5. reopen needs a written reason, and reopen + reclose leave the trial balance untouched.

Deterministic. Isolated temporary SQLite database; activity is stamped in the previous month by
patching the business clock (the same pattern the suites already use for month boundaries)."""
import os
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pclose_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pclose.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D  # noqa: E402


def last_month(today):
    first = today.replace(day=1)
    prev = first - timedelta(days=1)
    return f"{prev.year:04d}-{prev.month:02d}", prev


class PeriodCloseReconciliation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def tb(self, first, last):
        r = self.c.get(f"/api/ledger/trial-balance?date_from={first}&date_to={last}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_worked_month_close_freeze_reopen(self):
        month, prev = last_month(clock.today())
        first, last = f"{month}-01", prev.isoformat()
        rng = random.Random(20261204)
        worked = datetime(prev.year, prev.month, 20, 12, 0)

        db = SessionLocal()
        try:
            m = Medicine(name_en="Close Recon", name_ar="دواء قفل", barcode="PCREC1",
                         purchase_price=10, selling_price=30, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="PC-1", quantity=100,
                                 purchase_price=10, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            med = m.id
        finally:
            db.close()

        r = self.c.post("/api/suppliers", headers=self.h, json={"name_en": "Close Supplier", "name_ar": "مورد قفل"})
        self.assertEqual(r.status_code, 200, r.text)
        sup = r.json()["id"]

        # work the month: a shift with sales, an expense, a received PO and a part payment
        with mock.patch("app.core.clock.now", return_value=worked):
            r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 300.0})
            self.assertEqual(r.status_code, 200, r.text)
            sid = r.json()["id"]
            sold = Decimal("0")
            for i in range(5):
                r = self.c.post("/api/sales", headers=self.h,
                                json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                                      "items": [{"medicine_id": med, "quantity": rng.randint(1, 3)}]})
                self.assertEqual(r.status_code, 200, r.text)
                sold += D(str(r.json()["total_amount"]))
            self.assertGreater(sold, 0)
            r = self.c.post("/api/finance/expenses", headers=self.h,
                            json={"branch_id": 1, "category": "other", "description": "worked month bill",
                                  "amount": 75, "payment_method": "cash"})
            self.assertEqual(r.status_code, 200, r.text)
            r = self.c.post("/api/purchases", headers=self.h,
                            json={"supplier_id": sup, "branch_id": 1,
                                  "items": [{"medicine_id": med, "quantity_ordered": 10, "unit_cost": 10}]})
            self.assertEqual(r.status_code, 200, r.text)
            po = r.json()["id"]
            item_id = next(p for p in self.c.get("/api/purchases", headers=self.h).json() if p["id"] == po)["items"][0]["id"]
            r = self.c.post(f"/api/purchases/{po}/receive", headers=self.h,
                            json={"items": [{"item_id": item_id, "quantity_received": 10,
                                             "batch_number": "PCR-1", "expiry_date": (clock.today() + timedelta(days=400)).isoformat()}]})
            self.assertEqual(r.status_code, 200, r.text)
            r = self.c.post("/api/suppliers/payments", headers=self.h,
                            json={"supplier_id": sup, "amount": 40, "payment_method": "cash", "branch_id": 1})
            self.assertEqual(r.status_code, 200, r.text)
            r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h,
                            json={"counted_cash": 250.0, "difference_reason": "short at close", "notes": ""})
            self.assertEqual(r.status_code, 200, r.text)

        # a shift left open from inside the month must block the close and be named
        with mock.patch("app.core.clock.now", return_value=worked):
            r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 100.0})
            self.assertEqual(r.status_code, 200, r.text)
            blocker = r.json()["id"]
        r = self.c.post("/api/payroll/lock", headers=self.h, json={"month": month, "note": ""})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "early attempt"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_close_open_shift")
        self.assertIn(f"#{blocker}", r.json()["detail"])
        with mock.patch("app.core.clock.now", return_value=worked):
            r = self.c.post(f"/api/shifts/{blocker}/close", headers=self.h,
                            json={"counted_cash": 100.0, "difference_reason": "", "notes": ""})
            self.assertEqual(r.status_code, 200, r.text)

        before = self.tb(first, last)
        self.assertGreater(D(str(before["total_debit"])), 0)
        self.assertTrue(before["balanced"])

        # close: the frozen summary must equal the live books, and stay equal afterwards
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "month end"})
        self.assertEqual(r.status_code, 200, r.text)
        summary = r.json()["summary"]
        self.assertEqual(D(str(summary["total_debit"])), D(str(before["total_debit"])))
        self.assertEqual(D(str(summary["total_credit"])), D(str(before["total_credit"])))
        self.assertEqual(D(str(summary["net_income"])), D(str(before["net_income"])))
        after = self.tb(first, last)
        self.assertEqual(D(str(after["total_debit"])), D(str(before["total_debit"])))
        self.assertEqual(D(str(after["net_income"])), D(str(before["net_income"])))

        # the closed month refuses a late expense
        r = self.c.post("/api/finance/expenses", headers=self.h,
                        json={"branch_id": 1, "category": "other", "description": "late bill",
                              "amount": 50, "payment_method": "cash", "expense_date": f"{month}-25"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")

        # the locked payroll month refuses a new advance dated into it
        r = self.c.post("/api/advances", headers=self.h,
                        json={"user_id": 2, "amount": 100, "advance_date": f"{month}-05", "installments": 1, "note": "late"})
        self.assertNotEqual(r.status_code, 200, r.text)

        # double close is refused
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "again"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_already_closed")

        # reopen needs a reason; with one the books reopen unchanged and can close again
        r = self.c.post(f"/api/ledger/periods/{month}/reopen", headers=self.h, json={"reason": ""})
        self.assertEqual(r.status_code, 400, r.text)
        r = self.c.post(f"/api/ledger/periods/{month}/reopen", headers=self.h, json={"reason": "missed bill"})
        self.assertEqual(r.status_code, 200, r.text)
        reopened = self.tb(first, last)
        self.assertEqual(D(str(reopened["total_debit"])), D(str(before["total_debit"])))
        self.assertEqual(D(str(reopened["net_income"])), D(str(before["net_income"])))
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "re-close"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(D(str(r.json()["summary"]["total_debit"])), D(str(before["total_debit"])))


if __name__ == "__main__":
    unittest.main()
