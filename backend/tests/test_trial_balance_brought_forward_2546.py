"""A period trial balance starts from the balance the book carried, not from zero (#2546).

Before this, the trial balance summed only the entries inside the window it was given, so a November report began
every account at 0.00 and its "balance" column was November's movement wearing the name of a balance. It disagreed
with the balance sheet for the same day, and it looked just as authoritative. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tb2546_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as business_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, Expense, MedicineBatch, OpeningBalance, PartyOpeningBalance, PurchaseOrderItem, StockMovement,
)
from app.modules.platform.seed import seed_database  # noqa: E402

OPENING = date(2026, 10, 1)
NOV_FIRST, NOV_LAST = date(2026, 11, 1), date(2026, 11, 30)


def _an_empty_month() -> tuple[date, date]:
    """A month the book has no entries in, counted from the suite's frozen business clock.

    The seed writes its sales around the month the suite runs in (they are dated from the clock, not from a
    literal), so the empty window has to sit beyond them. This used to be written as January 2027: that was
    empty while the clock was in December 2026 and stopped being empty on 1 January 2027, when the seed's own
    sales landed inside it and this test failed on a premise it does not own."""
    year, month = business_today().year, business_today().month + 2
    if month > 12:
        year, month = year + 1, month - 12
    first = date(year, month, 1)
    after = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first, after - timedelta(days=1)


EMPTY_FIRST, EMPTY_LAST = _an_empty_month()


class BroughtForwardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(Expense).delete()
            # the seed's customers and suppliers carry itemised openings; this shop opens clean, so the
            # opening sent below is the whole of the receivables and payables it states
            db.query(PartyOpeningBalance).delete()
            # the seed's shelves hold stock and the seed's records carry its movements; this shop's stock is the
            # 2,000.00 figure entered below and nothing else
            db.query(StockMovement).delete()
            db.query(OpeningBalance).delete()
            db.query(PurchaseOrderItem).delete()  # the seed's orders booked stock too
            for b in db.query(MedicineBatch).all():
                b.quantity, b.loose_units = 0, 0
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # the shop opens on 1 October with 5,000.00 in the bank and 2,000.00 of stock. The party figures are
        # itemised per customer and supplier, so the opening carries the ones the seed already recorded.
        current = cls.c.get("/api/ledger/opening-balances", headers=cls.h).json()
        r = cls.c.put("/api/ledger/opening-balances", headers=cls.h,
                      json={"as_of": OPENING.isoformat(), "cash": 0, "bank": 5000, "inventory": 2000,
                            "receivables": current.get("receivables", 0),
                            "insurance_receivables": current.get("insurance_receivables", 0),
                            "payables": current.get("payables", 0), "note": "opening"})
        assert r.status_code == 200, r.text
        # and pays 300.00 of rent out of the bank in November
        with SessionLocal() as db:
            db.add(Expense(branch_id=cls.branch, category="rent", description="November rent",
                           amount=Decimal("300"), payment_method="bank", expense_date=date(2026, 11, 15)))
            db.commit()

    def tb(self, first, last):
        r = self.c.get("/api/ledger/trial-balance", headers=self.h,
                       params={"date_from": first.isoformat(), "date_to": last.isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    @staticmethod
    def row(tb, code):
        return {a["code"]: a for a in tb["accounts"]}.get(code)

    @staticmethod
    def money(v):
        return Decimal(str(v))

    def test_a_a_period_starts_from_the_balance_brought_forward(self):
        tb = self.tb(NOV_FIRST, NOV_LAST)
        self.assertTrue(tb["carried_forward"])
        self.assertEqual(tb["carried_forward_from"], "2026-10-31")
        bank, stock = self.row(tb, "1010"), self.row(tb, "1200")
        self.assertEqual(self.money(bank["opening_balance"]), Decimal("5000.00"))  # October's close, not zero
        self.assertEqual(self.money(bank["credit"]), Decimal("300.00"))            # November's own movement
        self.assertEqual(self.money(bank["balance"]), Decimal("4700.00"))          # and the balance it ends on
        self.assertEqual(self.money(stock["opening_balance"]), Decimal("2000.00"))
        self.assertEqual(self.money(stock["balance"]), Decimal("2000.00"))
        self.assertEqual(self.money(tb["net_income"]), Decimal("-300.00"))  # the month's expense, not the opening
        self.assertTrue(tb["balanced"])

    def test_b_the_whole_book_window_ends_on_the_same_balances(self):
        # the whole book of this shop is the opening day onwards; nothing is behind it, so nothing is carried forward
        book, period = self.tb(OPENING, NOV_LAST), self.tb(NOV_FIRST, NOV_LAST)
        self.assertFalse(book["carried_forward"])  # nothing behind it
        for code in ("1010", "1200"):
            self.assertEqual(self.money(self.row(book, code)["balance"]), self.money(self.row(period, code)["balance"]), code)

    def test_c_the_closing_balance_is_the_balance_sheet_figure(self):
        bs = self.c.get("/api/ledger/balance-sheet", headers=self.h,
                        params={"as_of": NOV_LAST.isoformat()}).json()
        assets = {a["code"]: self.money(a["amount"]) for a in bs["assets"]}
        tb = self.tb(NOV_FIRST, NOV_LAST)
        for code in ("1010", "1200"):
            self.assertEqual(self.money(self.row(tb, code)["balance"]), assets[code], code)

    def test_d_an_empty_period_still_shows_the_accounts_it_opens_with(self):
        # the window has no entries at all, so every figure in it is the balance brought forward
        tb = self.tb(EMPTY_FIRST, EMPTY_LAST)
        stock = self.row(tb, "1200")
        self.assertIsNotNone(stock, "an account with a balance but no movement in the window disappeared")
        self.assertEqual(self.money(stock["debit"]), Decimal("0.00"))
        self.assertEqual(self.money(stock["balance"]), self.money(stock["opening_balance"]))
        self.assertEqual(self.money(tb["net_income"]), Decimal("0.00"))
        self.assertTrue(tb["carried_forward"])


if __name__ == "__main__":
    unittest.main()
