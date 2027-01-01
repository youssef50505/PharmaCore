"""The receivables aging page at a shop's real size: the answer it prints, and what one page costs.

`/api/customers/aging` is the page the owner chases debt from, and it is one row per customer who owes.
Two things have to hold on it. First, every row must be the invoices behind the balance: the buckets add
up to what the customer owes, an invoice lands in the bucket its age puts it in, and a balance with no open
invoice behind it stays on the report in the current bucket instead of disappearing. Second, one page must
not cost a query per customer - the shop that carries 3,000 debtors is exactly the shop that opens this
page.

The first half is green. The second half is written down and still red: on main 2026-12-28 the page runs
`account_service._customer_rows`, six queries, once per indebted customer - 375 statements at 60 debtors and
735 at 120 - so the test that pins a constant cost is marked `expectedFailure` and names the finding.
Isolated DB.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_agingq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'agingq.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, insert, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

DEBTORS = 60          # customers added per chunk, each with four credit invoices
INVOICE = 50.0        # what one invoice asks for, unpaid
AGES = (0, 20, 45, 75, 120)  # one invoice in every bucket, plus one at the current edge
BUCKETS = ("current", "1-30", "31-60", "61-90", "90+")


def _money(value) -> float:
    return round(float(value), 2)


def _bucket_for(days: int) -> str:
    if days <= 0:
        return "current"
    if days <= 30:
        return "1-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


class AgingReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            cls.next_customer_id = (db.execute(text("SELECT COALESCE(MAX(id), 0) FROM customers")).scalar() or 0) + 1
        cls.client = TestClient(app)
        cls.headers = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]
        cls.debtors = 0
        cls.seeded = []  # (customer_id, {bucket: amount})
        cls._add_debtors()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def _add_debtors(cls):
        """A chunk of debtors, each with one unpaid credit invoice per age in AGES."""
        now = clock.now()
        with engine.begin() as conn:
            rows, invoices = [], []
            for i in range(DEBTORS):
                cid = cls.next_customer_id + cls.debtors + i
                owed = INVOICE * len(AGES)
                rows.append({
                    "id": cid, "name_en": f"AgingQ Debtor {cls.debtors + i:04d}",
                    "name_ar": f"مدين {cls.debtors + i:04d}", "phone": f"01220{cls.debtors + i:06d}",
                    "phone_key": f"01220{cls.debtors + i:06d}", "debt_balance": owed,
                    "created_at": now - timedelta(days=max(AGES)),
                })
                for k, age in enumerate(AGES):
                    invoices.append({
                        "invoice_number": f"AQ-INV-{cid:05d}-{k}",
                        "branch_id": cls.branch_id, "cashier_id": cls.admin_id, "customer_id": cid,
                        "subtotal": INVOICE, "total_amount": INVOICE, "total_cost": 0.0, "amount_paid": 0.0,
                        "payment_method": "credit", "status": "completed",
                        "created_at": now - timedelta(days=age, minutes=k),
                    })
                cls.seeded.append((cid, {_bucket_for(age): INVOICE for age in AGES}))
            conn.execute(insert(Customer.__table__), rows)
            conn.execute(insert(Sale.__table__), invoices)
        cls.debtors += DEBTORS

    def _aging(self):
        """(rows by customer id, statement count) for one page of the report."""
        seen = {"n": 0}

        def count(*_a, **_k):
            seen["n"] += 1

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = self.client.get("/api/customers/aging", headers=self.headers)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        return {row["customer_id"]: row for row in body["customers"]}, body, seen["n"]

    def test_TC_AGINGQ_01_every_row_is_the_invoices_behind_the_balance(self):
        rows, body, _ = self._aging()
        self.assertEqual(_money(body["total_outstanding"]), _money(sum(r["net_balance"] for r in rows.values())),
                         "the report's own total is not the sum of the customers it lists")
        for cid, expected in self.seeded[:5]:
            row = rows.get(cid)
            self.assertIsNotNone(row, f"debtor {cid} owes and is missing from the report")
            self.assertEqual(_money(row["debt_balance"]), _money(INVOICE * len(AGES)))
            self.assertEqual(_money(row["net_balance"]), _money(INVOICE * len(AGES)))
            self.assertEqual(_money(row["open_total"]), _money(INVOICE * len(AGES)))
            self.assertEqual({k: _money(v) for k, v in row["buckets"].items()},
                             {k: _money(expected.get(k, 0)) for k in BUCKETS},
                             f"debtor {cid} is in the wrong buckets")
            self.assertEqual(row["max_days_overdue"], max(AGES))
            self.assertEqual(_money(sum(row["buckets"].values())), _money(row["net_balance"]),
                             f"debtor {cid}'s buckets do not add up to the balance on the card")

    def test_TC_AGINGQ_02_a_balance_with_no_open_invoice_stays_in_the_current_bucket(self):
        cid = self.next_customer_id + self.debtors
        with engine.begin() as conn:
            conn.execute(insert(Customer.__table__), [{
                "id": cid, "name_en": "AgingQ Opening Balance", "name_ar": "رصيد افتتاحي",
                "phone": "01000000001", "phone_key": "01000000001", "debt_balance": 275.0,
                "created_at": clock.now(),
            }])
        rows, _, _ = self._aging()
        row = rows.get(cid)
        self.assertIsNotNone(row, "a customer who owes with no open invoice behind it fell off the report")
        self.assertEqual(_money(row["open_total"]), 0.0)
        self.assertEqual(_money(row["buckets"]["current"]), 275.0,
                         "an undated balance is not overdue, so it belongs in the current bucket")
        self.assertEqual(_money(row["overdue_total"]), 0.0)

    @unittest.expectedFailure
    def test_TC_AGINGQ_03_the_page_costs_the_same_however_many_customers_owe(self):
        """The finding this file was written for: one page must not cost six queries per indebted customer.

        Measured on main 2026-12-28: 60 debtors -> 375 statements, 120 debtors -> 735 - 360 of the 375 are the
        per-customer load, six each - and the time follows (a shop with 3,000 debtors pays it on every visit). `_customer_rows` loads a
        customer's statement in six queries and the report calls it once per row, so the page is linear in the
        number of people who owe. Fixing it is a code change and a separate PR; this test turns into an
        "unexpected success" the day the page is one query per page instead of one per customer.
        """
        _, _, before = self._aging()
        self.__class__._add_debtors()  # twice the debtors, same page
        _, _, after = self._aging()
        self.assertEqual(before, after, f"the aging page asked the database per customer: {before} -> {after}")


if __name__ == "__main__":
    unittest.main()
