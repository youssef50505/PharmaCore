"""Opening balances and the balance sheet: the sheet always balances, versions are kept, only the owner can write."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, OpeningBalance, PartyOpeningBalance, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

import pytest  # noqa: E402

# This file rebuilds the database in setUpClass (drop_all + create_all). That is safe in the
# single-process suite, where it owns its sqlite file, but under pytest-xdist the engine binds
# to the SHARED scratch database (conftest binds once), so the drop_all would wipe other files'
# state in the same worker and their rows would leak into these totals. Skip there.
pytestmark = pytest.mark.skipif(
    os.environ.get("PYTEST_XDIST_WORKER") is not None,
    reason="single-process only: setUpClass rebuilds the shared database",
)


class OpeningBalanceSheetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the seed records the demo customers' opening debt as party rows; this scenario sets the aggregate
            # openings itself, so those rows come out first (they would make receivables itemised)
            db.query(PartyOpeningBalance).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            db.add(Sale(invoice_number="BS-1", branch_id=br.id, cashier_id=admin.id, subtotal=100, tax_amount=14, total_amount=114,
                        total_cost=60, status="completed", payment_method="cash", created_at=datetime(2019, 3, 5, 10)))
            db.add(Expense(branch_id=br.id, category="rent", description="rent", amount=30, payment_method="cash",
                           expense_date=datetime(2019, 3, 6).date()))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        t = lambda u, p: {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.h, cls.cashier = t("admin", "admin123"), t("cashier", "cash123")

    def test_a_without_opening_balances_the_sheet_still_balances_and_says_so(self):
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-03-31", headers=self.h).json()
        self.assertFalse(b["opening_balances_recorded"])
        self.assertTrue(b["balanced"])
        tb = self.c.get("/api/ledger/trial-balance?date_from=2019-03-01&date_to=2019-03-31", headers=self.h).json()
        self.assertFalse(tb["opening_balances_recorded"])
        self.assertFalse(tb["opening_included"])

    def _recorded_opening_date(self):
        rec = self.c.get("/api/ledger/opening-balances", headers=self.h).json()
        self.assertTrue(rec.get("recorded"), rec)
        return date.fromisoformat(rec["as_of"])

    def test_a1_a_period_that_ends_before_the_opening_does_not_claim_it(self):
        """An opening dated after the period says nothing about the period, so the trial balance must not claim it.
        It used to say "recorded" for any period at all, because it only asked whether a row existed."""
        as_of = self._recorded_opening_date()
        end = as_of - timedelta(days=1)
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={end.replace(day=1)}&date_to={end}", headers=self.h).json()
        self.assertFalse(tb["opening_balances_recorded"], tb)
        self.assertFalse(tb["opening_included"], tb)

    def test_a2_a_period_that_ends_on_or_after_the_opening_claims_it(self):
        as_of = self._recorded_opening_date()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={as_of.replace(day=1)}&date_to={as_of}", headers=self.h).json()
        self.assertTrue(tb["opening_balances_recorded"], tb)
        self.assertTrue(tb["opening_included"], tb)

    def test_b_opening_balances_flow_into_journal_and_balance_sheet_and_keep_versions(self):
        put = lambda **kw: self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": "2019-03-01", **kw})
        self.assertEqual(put(cash=1000, bank=500, inventory=2000, payables=700).status_code, 200)
        r = put(cash=1000, bank=500, inventory=2000, payables=800, note="fixed")
        self.assertEqual(r.json()["version"], 2)
        self.assertEqual(r.json()["payables"], 800.0)
        db = SessionLocal()
        try:
            # both versions the owner saved are kept. Version 0 is the demo seed's own baseline row, not an
            # owner entry, so it is not one of the two versions this test writes.
            self.assertEqual(db.query(OpeningBalance).filter(OpeningBalance.version > 0).count(), 12)
        finally:
            db.close()
        j = self.c.get("/api/ledger/journal?date_from=2019-03-01&date_to=2019-03-31", headers=self.h).json()
        op = next(e for e in j["entries"] if e["source"] == "opening")
        self.assertAlmostEqual(sum(l["debit"] for l in op["lines"]), sum(l["credit"] for l in op["lines"]))
        for rng, included in (("2019-03-01&date_to=2019-03-31", True), ("2019-03-10&date_to=2019-03-31", False)):
            tb = self.c.get(f"/api/ledger/trial-balance?date_from={rng}", headers=self.h).json()
            self.assertTrue(tb["opening_balances_recorded"])
            self.assertEqual(tb["opening_as_of"], "2019-03-01")
            self.assertEqual(tb["opening_included"], included)
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-03-31", headers=self.h).json()
        self.assertTrue(b["opening_balances_recorded"])
        self.assertTrue(b["balanced"])
        amounts = {a["code"]: a["amount"] for a in b["assets"]}
        self.assertEqual(amounts["1000"], 1000 + 114 - 30)      # cash: opening + the sale - the rent
        self.assertEqual(amounts["1200"], 2000 - 60)            # stock: opening - cost of what was sold
        self.assertEqual(b["equity"]["opening_equity"], 1000 + 500 + 2000 - 800)
        self.assertEqual(b["equity"]["profit_since_opening"], 100 - 60 - 30)
        self.assertEqual({a["code"]: a["amount"] for a in b["liabilities"]}["2100"], 14.0)

    def _ensure_opening_balances(self):
        """Record the March 2019 opening balances when an earlier test has not: each test owns its own state."""
        if self.c.get("/api/ledger/opening-balances", headers=self.h).json().get("recorded"):
            return
        r = self.c.put("/api/ledger/opening-balances", headers=self.h,
                       json={"as_of": "2019-03-01", "cash": 1000, "bank": 500, "inventory": 2000, "payables": 800})
        self.assertEqual(r.status_code, 200, r.text)

    def test_b_zz_cash_flow_matches_the_balance_sheet_cash(self):
        self._ensure_opening_balances()
        cf = self.c.get("/api/ledger/cash-flow?date_from=2019-03-01&date_to=2019-03-31", headers=self.h).json()
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-03-31", headers=self.h).json()
        cash = sum(a["amount"] for a in b["assets"] if a["code"] in ("1000", "1010"))
        self.assertAlmostEqual(cf["closing"], cash, places=2)
        lines = {l["source"]: l for l in cf["lines"]}
        self.assertEqual(lines["sales"]["inflow"], 114.0)
        self.assertEqual(lines["expenses"]["outflow"], 30.0)
        # a later month starts from the March closing position
        apr = self.c.get("/api/ledger/cash-flow?date_from=2019-04-01&date_to=2019-04-30", headers=self.h).json()
        self.assertAlmostEqual(apr["opening"], cash, places=2)
        self.assertTrue(apr["opening_known"])

    def test_b_zzz_reconciliation_shows_the_payables_difference(self):
        self._ensure_opening_balances()
        from app.models import Supplier
        db = SessionLocal()
        try:
            db.query(Supplier).update({"balance_due": 0.0})
            first = db.query(Supplier).order_by(Supplier.id).first()
            first.balance_due = 800.0  # what the opening balances say we owed
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/ledger/reconciliation?as_of=2019-03-31", headers=self.h).json()
        self.assertEqual(r["payables"], {"ledger": 800.0, "suppliers": 800.0, "difference": 0.0, "matches": True,
                                         "unapplied_supplier_credit": 0.0, "difference_without_unapplied_credit": 0.0})
        self.assertTrue(r["balance_sheet_balanced"])
        db = SessionLocal()
        try:
            db.query(Supplier).order_by(Supplier.id).first().balance_due = 750.0
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/ledger/reconciliation?as_of=2019-03-31", headers=self.h).json()
        self.assertEqual(r["payables"]["difference"], 50.0)
        self.assertFalse(r["payables"]["matches"])

    def test_c_only_the_owner_writes_and_negative_amounts_are_refused(self):
        body = {"as_of": "2019-03-01", "cash": 1}
        self.assertEqual(self.c.put("/api/ledger/opening-balances", headers=self.cashier, json=body).status_code, 403)
        self.assertEqual(self.c.get("/api/ledger/balance-sheet", headers=self.cashier).status_code, 403)
        self.assertEqual(self.c.put("/api/ledger/opening-balances", headers=self.h, json={**body, "cash": -5}).status_code, 422)
        self.assertEqual(self.c.get("/api/ledger/cash-flow?date_from=2019-03-01&date_to=2019-03-31", headers=self.cashier).status_code, 403)


if __name__ == "__main__":
    unittest.main()
