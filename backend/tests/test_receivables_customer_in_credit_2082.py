"""A customer in credit appears in the receivables aging instead of vanishing (#2082).

The supplier side had the same defect and it was fixed there first: a party whose balance sits the other way was dropped
from the report entirely, so the total looked authoritative and was missing a term. On the customer side a credit means
we hold their money, which is a position the shop has to be able to see.

`debt_balance` stays the stored figure; `net_balance` is derived beside it; the row carries `in_credit` and `credit`, and
the summary carries `customers_in_credit` and `credit_total`, the same names in the same places as the payables report.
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


class ReceivablesInCreditTests(unittest.TestCase):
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

    def test_a_customer_in_credit_is_on_the_report_with_the_right_sign_and_counted(self):
        before = self._aging()
        db = SessionLocal()
        try:
            cust = Customer(name_en="Overpaid Customer", name_ar="عميل دفع زيادة", phone="01000000099",
                            debt_balance=-500.0)
            db.add(cust)
            db.commit()
            cid = cust.id
        finally:
            db.close()

        after = self._aging()
        row = next((e for e in after["customers"] if e["customer_id"] == cid), None)
        self.assertIsNotNone(row, "a customer in credit has to appear in the receivables aging")
        self.assertTrue(row["in_credit"])
        self.assertEqual(D(row["credit"]), D("500.00"))
        self.assertEqual(D(row["debt_balance"]), D("-500.00"))  # the stored figure is not rewritten
        self.assertEqual(D(row["net_balance"]), D("-500.00"))
        self.assertEqual(sum(D(v) for v in row["buckets"].values()), D(row["open_total"]) - D(row["credit"]))

        self.assertEqual(after["customers_in_credit"], before["customers_in_credit"] + 1)
        assert_money_delta(self, before["credit_total"], after["credit_total"], "500.00", "the credit total")
        assert_money_delta(self, before["total_outstanding"], after["total_outstanding"], "-500.00",
                           "the outstanding total")
