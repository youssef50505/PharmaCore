"""A customer who owes but has no open invoices appears in the receivables aging (#2082).

The supplier side had the same defect: a party the report could not bucket was dropped, so the total looked authoritative
and was missing a term. On the customer side the reachable case is a balance with no invoice behind it - a per-party
opening balance or a manual debt edit - which lives in account 1100 and used to vanish from the aging.

A customer cannot be in credit at all today: `ck_customers_debt_non_negative` refuses a negative balance and
record_payment refuses anything above the debt with `payment_exceeds_debt`. That is a business-rule question for the
owner, not a defect, so this file tests the reachable case only.

`debt_balance` stays the stored figure and `net_balance` is derived beside it, as on a supplier.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recv2082_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r2082.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import assert_money_delta  # noqa: E402

D = lambda v: Decimal(str(v or 0))  # noqa: E731


class ReceivablesNoInvoicesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _aging(self):
        r = self.c.get("/api/customers/aging", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_balance_with_no_open_invoice_is_still_on_the_report(self):
        before = self._aging()
        db = SessionLocal()
        try:
            cust = Customer(name_en="Opening Balance Customer", name_ar="عميل رصيد افتتاحي",
                            phone="01000000099", debt_balance=500.0)
            db.add(cust)
            db.commit()
            cid = cust.id
        finally:
            db.close()

        after = self._aging()
        row = next((e for e in after["customers"] if e["customer_id"] == cid), None)
        self.assertIsNotNone(row, "a customer who owes has to appear even with no open invoice behind the balance")
        self.assertEqual(D(row["debt_balance"]), D("500.00"))  # the stored figure is not rewritten
        self.assertEqual(D(row["net_balance"]), D("500.00"))
        self.assertEqual(D(row["open_total"]), D("0.00"))
        # an undated balance is current, never overdue
        self.assertEqual(D(row["buckets"]["current"]), D("500.00"))
        self.assertEqual(D(row["overdue_total"]), D("0.00"))
        assert_money_delta(self, before["total_outstanding"], after["total_outstanding"], "500.00",
                           "the outstanding total")
