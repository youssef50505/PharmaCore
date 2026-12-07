"""The demo data has to be a shop that works (#2079).

It is the first thing anyone opening the app sees - the owner's team, a review, a buyer. Before this the demo showed
1200 at -10,768 against 138,054 of stock on the shelves, a bank at -30,573 and a 41,696 loss for the month, and the
balance sheet still said `balanced`. Anyone reading that would think the program produced nonsense rather than that
the data was a fixture.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_demoseed_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seed.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import clock  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.integrity import build_report  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import inventory_cost_on_hand  # noqa: E402


def inventory_on_the_books(db):
    """What account 1200 says the stock is worth, read through the same journal the balance sheet reads."""
    opening = ledger.current_opening(db)
    start = opening["as_of"] if opening else date(2000, 1, 1)
    trial = ledger.trial_balance(ledger.journal(db, start, clock.today()))
    for row in trial["accounts"]:
        if row["code"] == ledger.INVENTORY_ACCOUNT:
            return Decimal(str(row["balance"]))
    return Decimal("0")


def login(c, u="admin", p="admin123"):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DemoSeedIsCoherentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the demo seed is this test's fixture; set it here, not only at import: another module in the same pytest process may have moved it
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_books_match_the_shelves(self):
        db = SessionLocal()
        try:
            shelves, books = inventory_cost_on_hand(db), inventory_on_the_books(db)
        finally:
            db.close()
        self.assertGreater(shelves, 0)
        self.assertEqual(books, shelves, "the demo's 1200 does not equal the cost of its own batches")

    def test_the_scan_is_clean(self):
        db = SessionLocal()
        try:
            report = build_report(db)
        finally:
            db.close()
        problems = [r for r in report["results"] if r["count"]]
        self.assertEqual(problems, [], problems)

    def test_the_sheet_says_the_opening_is_recorded(self):
        sheet = self.c.get("/api/ledger/balance-sheet", headers=self.admin).json()
        self.assertTrue(sheet["opening_balances_recorded"])
        self.assertGreater(sheet["equity"]["opening_equity"], 0, "the owner's capital is not on the books")

    def test_the_demo_shop_is_profitable_and_its_bank_is_not_negative(self):
        sheet = self.c.get("/api/ledger/balance-sheet", headers=self.admin).json()
        accounts = {row["code"]: row["amount"] for row in sheet["assets"]}
        self.assertGreater(accounts["1010"], 0, f"the demo's bank account is {accounts['1010']}: a shop that cannot pay")
        self.assertGreater(sheet["equity"]["profit_since_opening"], 0,
                           f"the demo shows a {sheet['equity']['profit_since_opening']} loss since opening")
        self.assertTrue(sheet["balanced"])
