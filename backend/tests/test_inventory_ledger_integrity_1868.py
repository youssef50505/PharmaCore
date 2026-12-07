"""Account 1200 has to equal the cost of the stock on the shelves (#1868).

The shop's opening stock never reached the books: 1200 read -10,768.00 EGP while the shelves held 138,054.00, the
sheet still said `balanced: true`, and no check compared the inventory account to the batches. Every other check
compared invoices to invoices and balances to balances. This is the check that closes that hole, and the warning
that tells the owner the sheet cannot be complete while no opening inventory is recorded.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inv1868_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'inv.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed with stock, sales and one purchase order: the case that failed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import OpeningBalance, PartyOpeningBalance, User  # noqa: E402
from app.modules.finance import ledger_service  # noqa: E402
from app.modules.platform.integrity import _inventory_on_the_books, build_report  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D, inventory_cost_on_hand  # noqa: E402

KEY = "inventory_ledger_vs_stock"


def inventory_check(report):
    return next(r for r in report["results"] if r["key"] == KEY)


def login(c, u="admin", p="admin123"):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def seed_without_opening_balances():
    """The shop this check exists for: stock on the shelves, cost of goods sold booked against an empty 1200, and
    nobody ever recorded what the shop started with. The demo seed records its opening balances now (#2079), so the
    scenario is built by taking them back out."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        db.query(OpeningBalance).delete()
        db.commit()
    finally:
        db.close()


class InventoryAgainstStockTests(unittest.TestCase):
    """Stock on the shelves, no opening balance: the case that was invisible until this check existed."""

    @classmethod
    def setUpClass(cls):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the demo seed is this test's fixture; set it here, not only at import: another module in the same pytest process may have moved it
        seed_without_opening_balances()
        cls.c = TestClient(app)
        cls.admin = login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_scan_fails_and_names_both_numbers(self):
        db = SessionLocal()
        try:
            report = build_report(db)
            shelves = inventory_cost_on_hand(db)
        finally:
            db.close()
        row = inventory_check(report)
        self.assertGreater(shelves, 0, "the demo seed is supposed to leave stock on the shelves")
        self.assertEqual(row["severity"], "error")
        self.assertEqual(row["count"], 1, row)
        self.assertIn(f"{shelves:.2f}", row["label_en"], row["label_en"])
        self.assertFalse(report["ok"], "an inventory account that does not match the shelves is not an ok report")

    def test_the_balance_sheet_says_the_opening_inventory_is_missing(self):
        sheet = self.c.get("/api/ledger/balance-sheet", headers=self.admin).json()
        codes = [w["code"] for w in sheet["warnings"]]
        self.assertIn("opening_inventory_missing", codes, sheet["warnings"])
        warning = next(w for w in sheet["warnings"] if w["code"] == "opening_inventory_missing")
        self.assertGreater(warning["inventory_value"], 0)
        self.assertFalse(warning["opening_balances_recorded"])
        self.assertIn("EGP", warning["message_en"])
        self.assertIn("جنيه", warning["message_ar"])
        self.assertTrue(sheet["balanced"], "the sheet still balances - that is exactly why the warning has to be said")


class RecordingTheOpeningInventoryTests(unittest.TestCase):
    """The same shop after the owner records the stock that was already there: both the check and the warning go quiet."""

    @classmethod
    def setUpClass(cls):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the demo seed is this test's fixture; set it here, not only at import: another module in the same pytest process may have moved it
        seed_without_opening_balances()
        cls.c = TestClient(app)
        cls.admin = login(cls.c)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_recording_the_opening_inventory_silences_both(self):
        db = SessionLocal()
        try:
            shelves = inventory_cost_on_hand(db)
            books = _inventory_on_the_books(db)  # the same two numbers the check compares, read the same way
            admin = db.query(User).filter(User.username == "admin").first()
            admin_id = admin.id
            # the demo seed itemises the opening debt per customer, so the aggregate has to be sent back unchanged
            itemised = {"customer": D("0"), "supplier": D("0")}
            for row in db.query(PartyOpeningBalance).all():
                itemised[row.kind] += D(str(row.amount or 0))
        finally:
            db.close()
        opening = shelves - books  # what 1200 was never given: the stock that was already there on day one
        self.assertGreater(opening, 0)
        r = self.c.put("/api/ledger/opening-balances", headers=self.admin, json={
            "as_of": "2020-01-01", "cash": 0, "bank": 0, "inventory": float(opening),
            "receivables": float(itemised["customer"]), "insurance_receivables": 0,
            "payables": float(itemised["supplier"]), "note": "opening stock"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = inventory_check(build_report(db))
        finally:
            db.close()
        self.assertEqual(row["count"], 0, row["label_en"])
        sheet = self.c.get("/api/ledger/balance-sheet", headers=self.admin).json()
        self.assertEqual([w["code"] for w in sheet["warnings"]], [])
        self.assertTrue(admin_id)


class NoStockTests(unittest.TestCase):
    """A shop with nothing on the shelves says nothing: zero rows of opening balance and zero stock agree."""

    @classmethod
    def setUpClass(cls):
        # this is the empty-shop case: a bare seed with no demo rows. Take the flag out for this class only and
        # put it back in tearDownClass - the env is process-wide, so leaving it out empties the database of every
        # module that runs after this one in the same pytest process (test_ledger_opening_balance_sheet failed on
        # a None user exactly this way).
        os.environ.pop("PHARMACORE_DEMO_DATA", None)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)  # a bare seed has no users to log in as, so this class asks the sheet's own function

    @classmethod
    def tearDownClass(cls):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"  # leave the process as this module found it
        engine.dispose()

    def test_an_empty_shop_is_quiet(self):
        db = SessionLocal()
        try:
            row = inventory_check(build_report(db))
            self.assertEqual(inventory_cost_on_hand(db), 0)
            warnings = ledger_service._balance_sheet_warnings(db)
        finally:
            db.close()
        self.assertEqual(row["count"], 0)
        self.assertEqual(warnings, [])
