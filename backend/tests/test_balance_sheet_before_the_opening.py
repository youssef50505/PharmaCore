"""A balance sheet dated before the opening balances is not an empty sheet (#2200).

The opening balance is a snapshot of what the shop already had: it replaces the records booked before its own date,
and it belongs on a sheet dated on or after it. It is not the first day of the journal.

`balance_sheet` used to start the journal at the opening date and hand back an empty sheet for any earlier day: every
asset zero, every liability zero, and `balanced: true`. A sheet that says nothing passes every check there is, so the
purchases, the payroll advance and the insurance claims booked on those days disappeared without a word. The entries
were never lost - a direct read of the journal still shows them - the sheet just refused to look at them.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bs_open_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, ClaimSettlement, EmployeeAdvance, InsuranceCompany, OpeningBalance, Sale,  # noqa: E402
                        SaleClaim, SaleReturn, User)
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

OPENING_DAY = clock.today() - timedelta(days=1)      # after every seeded record, so those records sit before it
BEFORE = clock.today() - timedelta(days=2)           # a day inside the books, before the opening was taken
ADVANCE_DAY = BEFORE - timedelta(days=1)
ADVANCE = 600.0


def _balances(entries):
    return {r["code"]: r["balance"] for r in trial_balance(entries)["accounts"]}


def _records_only(entries):
    """The journal's own records, with the opening snapshot left out: the snapshot is compared on its own."""
    return _balances([e for e in entries if e["source"] != "opening"])


class BalanceSheetBeforeTheOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            staff = db.query(User).filter(User.id != admin.id).first() or admin
            db.add_all([
                OpeningBalance(version=1, as_of=OPENING_DAY, account="1000", amount=15000.0, note="drawer",
                               created_by=admin.id),
                OpeningBalance(version=1, as_of=OPENING_DAY, account="1010", amount=60000.0, note="bank",
                               created_by=admin.id),
                OpeningBalance(version=1, as_of=OPENING_DAY, account="1200", amount=50000.0, note="shelves",
                               created_by=admin.id),
                # money handed to an employee before the opening was taken: it is on the books, so it is on the sheet
                EmployeeAdvance(user_id=staff.id, amount=ADVANCE, advance_date=ADVANCE_DAY, installments=1,
                                status="active", ledger_booked=True, created_by=admin.id),
            ])
            # an insured invoice from 2019, its company share, a return that takes part of it back and a settlement:
            # 150 owed, 75 reversed, 40 settled, so 35 is still owed and 1110 must show it
            branch = db.query(Branch).order_by(Branch.id).first()
            company = InsuranceCompany(name_en="Before Opening Insurer", kind="insurer")
            db.add(company)
            db.flush()
            insured = Sale(invoice_number="BS-INS-1", branch_id=branch.id, cashier_id=admin.id, subtotal=200,
                           tax_amount=0, total_amount=200, total_cost=100, status="completed", payment_method="cash",
                           created_at=datetime(2019, 5, 3, 10))
            db.add(insured)
            db.flush()
            db.add(SaleClaim(sale_id=insured.id, company_id=company.id, coverage_pct=75, company_share=150,
                             customer_share=50, reversed_amount=75, settled_amount=40))
            db.add(SaleReturn(sale_id=insured.id, branch_id=branch.id, user_id=admin.id, refund_method="cash",
                              refund_amount=100, company_part=75, created_at=datetime(2019, 5, 4, 12)))
            db.add(ClaimSettlement(company_id=company.id, amount=40, method="bank", user_id=admin.id,
                                   created_at=datetime(2019, 5, 10, 9)))
            db.commit()
            cls.claims = float(sum((c.company_share or 0) - (c.reversed_amount or 0) - (c.settled_amount or 0)
                                   for c in db.query(SaleClaim).all()))
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()
        cls.h = {"Authorization": "Bearer " + login["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, day):
        r = self.c.get(f"/api/ledger/balance-sheet?as_of={day.isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_a_sheet_before_the_opening_date_shows_the_records_it_has(self):
        b = self.sheet(BEFORE)
        assets = {a["code"]: a["amount"] for a in b["assets"]}
        db = SessionLocal()
        try:
            expected = _balances(journal(db, date(2000, 1, 1), BEFORE))
        finally:
            db.close()
        # every account the journal holds up to that day is on the sheet, at the figure the journal gives it
        self.assertAlmostEqual(assets["1200"], expected["1200"], places=2)
        self.assertNotEqual(assets["1200"], 0.0, "the seeded purchases are on the books and must be on the sheet")
        # the advance handed over before the opening is still an asset, not a zero
        self.assertAlmostEqual(assets["1300"], ADVANCE, places=2)
        # and the insurance the company still owes on a 2019 invoice: 150 owed, 75 reversed, 40 settled
        self.assertAlmostEqual(assets["1110"], 35.0, places=2)
        self.assertAlmostEqual(assets["1110"], expected["1110"], places=2)
        self.assertTrue(b["balanced"], "a sheet with the books on it must balance")

    def test_b_reconciliation_before_the_opening_date_agrees_with_the_claims(self):
        r = self.c.get(f"/api/ledger/reconciliation?as_of={BEFORE.isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["insurance"]["ledger"], self.claims, places=2)
        self.assertAlmostEqual(body["insurance"]["claims"], self.claims, places=2)
        self.assertTrue(body["insurance"]["matches"], "the ledger and the claims disagree only because the sheet was empty")
        self.assertTrue(body["before_opening"])

    def test_c_the_sheet_on_the_opening_day_does_not_count_what_came_before_twice(self):
        b = self.sheet(OPENING_DAY)
        assets = {a["code"]: a["amount"] for a in b["assets"]}
        db = SessionLocal()
        try:
            on_the_day = _records_only(journal(db, OPENING_DAY, OPENING_DAY))
            since_the_beginning = _records_only(journal(db, date(2000, 1, 1), OPENING_DAY))
        finally:
            db.close()
        # the opening snapshot replaces the records before it: each account is the opening plus that day's own
        # movements, and nothing from the days before it
        self.assertAlmostEqual(assets["1000"], 15000.0 + on_the_day.get("1000", 0.0), places=2)
        self.assertAlmostEqual(assets["1200"], 50000.0 + on_the_day.get("1200", 0.0), places=2)
        # reading the journal from the beginning here would add the pre-opening days on top of the snapshot
        self.assertNotAlmostEqual(assets["1000"], 15000.0 + since_the_beginning.get("1000", 0.0), places=2)
        self.assertFalse(b["before_opening"])

    def test_d_the_sheet_says_out_loud_when_it_is_dated_before_the_opening(self):
        b = self.sheet(BEFORE)
        warnings = [w for w in b.get("warnings", []) if w["code"] == "as_of_before_opening"]
        self.assertEqual(len(warnings), 1, b.get("warnings"))
        self.assertIn(OPENING_DAY.isoformat(), warnings[0]["message_en"])
        self.assertIn(OPENING_DAY.isoformat(), warnings[0]["message_ar"])
        self.assertEqual(warnings[0]["opening_as_of"], OPENING_DAY.isoformat())
        # and it is silent on a day the opening covers
        self.assertEqual([w for w in self.sheet(OPENING_DAY).get("warnings", []) if w["code"] == "as_of_before_opening"], [])


if __name__ == "__main__":
    unittest.main()
