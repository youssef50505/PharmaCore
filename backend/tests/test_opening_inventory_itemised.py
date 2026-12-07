"""Opening inventory is itemised stock records, an import is never profit, and opening entries exist per branch (#1720).

The owner's ruling on #1516, measured against the three rules: 1200 is the shelf by construction (quantities and cost),
stock that arrives without a purchase books against opening equity and never against profit, and a branch view carries
its own opening instead of reading 0 against the shop's figure. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_opening_itemised_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oi.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "0"  # a clean shop: users and branches only, no trading history
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification, OpeningBalance, StockMovement, User  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform import alerts  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OpeningInventoryItemisedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            while db.query(Branch).count() < 2:
                n = db.query(Branch).count() + 1
                db.add(Branch(name_en=f"Branch {n}", name_ar=f"فرع {n}", code=f"BR-{n}", address="", phone="",
                              manager_name="", is_main=db.query(Branch).count() == 0))
                db.flush()
            if not db.query(User).filter(User.username == "admin").first():
                db.add(User(username="admin", password_hash="x", role="admin", is_active=True,
                            full_name_en="Owner", full_name_ar="المالك", branch_id=db.query(Branch).first().id))
            db.add(Medicine(name_en="Test tablets", name_ar="أقراص", barcode="9900000000017", purchase_price=6.0,
                            selling_price=10.0, min_stock=0))
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.db = SessionLocal()
        db = self.db
        # a clean set of books between tests: only what the test itself wrote
        for model in (StockMovement, OpeningBalance, Notification, MedicineBatch):
            db.query(model).delete()
        db.commit()
        self.admin = db.query(User).filter(User.username == "admin").first()
        self.med = db.query(Medicine).order_by(Medicine.id).first()
        self.branch = db.query(Branch).order_by(Branch.id).first()
        self.other = db.query(Branch).order_by(Branch.id).offset(1).first()
        self.as_of = clock.today() - timedelta(days=5)

    def tearDown(self):
        self.db.close()

    # helpers -----------------------------------------------------------------------------------------------------
    def opening(self, **amounts):
        version = (self.db.query(OpeningBalance).order_by(OpeningBalance.version.desc()).first().version
                   if self.db.query(OpeningBalance).count() else 0) + 1
        for account, value in amounts.items():
            self.db.add(OpeningBalance(version=version, as_of=self.as_of, account=account, amount=value))
        self.db.commit()

    def movement(self, value_per_tablet: str, quantity: int, reference_type=None, when=None, branch=None,
                 movement_type="adjustment_in"):
        """A stock row shaped the way the import and the opening quantity write it: cost stamped per tablet."""
        batch = MedicineBatch(medicine_id=self.med.id, branch_id=(branch or self.branch.id),
                              batch_number=f"B{clock.now().strftime('%H%M%S%f')}",
                              expiry_date=clock.today() + timedelta(days=365), quantity=abs(quantity), initial_quantity=abs(quantity),
                              purchase_price=float(value_per_tablet), selling_price=float(value_per_tablet), status="active")
        self.db.add(batch)
        self.db.flush()
        self.db.add(StockMovement(medicine_id=self.med.id, batch_id=batch.id, branch_id=batch.branch_id,
                                  movement_type=movement_type, reference_type=reference_type,
                                  quantity_change=quantity, unit_cost=float(value_per_tablet), units_per_box=1,
                                  unit_cost_per_tablet=float(value_per_tablet),
                                  reason="test", user_id=self.admin.id, created_at=when or clock.now()))
        self.db.commit()

    def sheet(self, as_of=None):
        return ledger.balance_sheet(self.db, as_of or clock.today())

    def asset(self, sheet, code):
        return next((Decimal(str(a["amount"])) for a in sheet["assets"] if a["code"] == code), Decimal("0"))

    def book(self, code):
        """The ledger balance of one account (debit positive), so a gain reads where the entry put it."""
        tb = ledger.trial_balance(ledger.journal(self.db, self.as_of, clock.today()))
        return next((Decimal(str(a["balance"])) for a in tb["accounts"] if a["code"] == code), Decimal("0"))

    # 1. a lump sum is not inventory ------------------------------------------------------------------------------
    def test_a_lump_sum_opening_never_becomes_inventory(self):
        self.opening(**{"1200": 2000})
        sheet = self.sheet()
        self.assertEqual(self.asset(sheet, "1200"), Decimal("0.00"))  # the shelf is empty, so 1200 is empty
        self.assertTrue(sheet["balanced"])
        self.assertEqual(sheet["inventory_stated"], 2000.0)
        self.assertEqual(sheet["inventory_records"], 0.0)
        warning = sheet["inventory_warning"]
        self.assertEqual(warning["stated"], 2000.0)
        self.assertEqual(warning["records"], 0.0)
        self.assertEqual(warning["difference"], 2000.0)
        self.assertIn("2,000.00", warning["message_en"])
        self.assertIn("٢٬٠٠٠٫٠٠", warning["message_ar"])  # Arabic-Indic money in the Arabic sentence
        self.assertTrue(warning["next_step_ar"])
        # nothing in the journal debits 1200 for it: no opening entry is written at all for a bare lump sum
        entries = ledger.journal(self.db, self.as_of, clock.today())
        self.assertNotIn("1200", [a for e in entries for a, _d, _c in e["lines"]])

    # 2. itemised opening stock is the shelf -----------------------------------------------------------------------
    def test_itemised_opening_stock_is_what_1200_carries(self):
        self.movement("6", 100, when=clock.now() - timedelta(days=6))  # 100 tablets at 6.00, before the opening day
        self.opening(**{"1200": 2000})
        sheet = self.sheet()
        self.assertEqual(self.asset(sheet, "1200"), Decimal("600.00"))  # the records, not the stated 2,000
        self.assertEqual(sheet["inventory_records"], 600.0)
        self.assertTrue(sheet["balanced"])
        # the owner's figure is still his to settle, and the screen says by how much
        self.assertEqual(sheet["inventory_warning"]["difference"], 1400.0)
        entry = next(e for e in ledger.journal(self.db, self.as_of, clock.today()) if e["source"] == "opening")
        self.assertIn(("1200", Decimal("600.00"), ledger.ZERO), entry["lines"])
        self.assertIn(("3000", ledger.ZERO, Decimal("600.00")), entry["lines"])

    # 3. an import is never profit --------------------------------------------------------------------------------
    def test_an_import_after_the_opening_books_equity_and_never_profit(self):
        self.opening(**{"1200": 2000})
        self.movement("6", 100, reference_type="catalog_import")  # 600.00 arriving with no supplier invoice
        sheet = self.sheet()
        self.assertEqual(self.asset(sheet, "1200"), Decimal("600.00"))
        self.assertEqual(sheet["inventory_records"], 600.0)
        self.assertEqual(sheet["equity"]["profit_since_opening"], 0.0)  # nobody earned this
        self.assertEqual(self.book("6900"), Decimal("0.00"))  # an import never touches the gain account
        self.assertTrue(sheet["balanced"])
        import_entry = next(e for e in ledger.journal(self.db, self.as_of, clock.today()) if e["source"] == "opening_stock")
        self.assertEqual([(a, d, c) for a, d, c in import_entry["lines"]],
                         [("1200", Decimal("600.00"), ledger.ZERO), ("3000", ledger.ZERO, Decimal("600.00"))])

    # 4. a manual correction and a sale stay where #1685 put them --------------------------------------------------
    def test_a_manual_adjustment_still_books_against_6900(self):
        self.opening(**{"1200": 2000})
        self.movement("6", 50, reference_type="ADJUSTMENT")  # a person correcting the shelf: 300.00 found
        self.movement("6", -20, reference_type="ADJUSTMENT", movement_type="adjustment_out")  # 120.00 gone
        sheet = self.sheet()
        self.assertEqual(self.asset(sheet, "1200"), Decimal("180.00"))  # 300.00 found - 120.00 lost
        self.assertEqual(self.book("6900"), Decimal("-180.00"))  # a net gain of 180, the way #1685 established  # a gain, the way #1685 established
        self.assertTrue(sheet["balanced"])
        self.assertEqual(sheet["equity"]["profit_since_opening"], 180.0)

    # 5. every branch carries its own opening ----------------------------------------------------------------------
    def test_each_branch_carries_its_own_opening_and_the_shop_is_their_sum(self):
        self.assertIsNotNone(self.other, "the seed needs two branches for this test")
        self.movement("6", 100, when=clock.now() - timedelta(days=6), branch=self.branch.id)  # 600.00 in branch 1 only
        self.opening(**{"1200": 2000, "1000": 1000})
        shop = self.asset(self.sheet(), "1200")
        first = ledger.trial_balance(ledger.journal(self.db, self.as_of, clock.today(), self.branch.id))
        second = ledger.trial_balance(ledger.journal(self.db, self.as_of, clock.today(), self.other.id))
        bal = lambda tb, code: next((Decimal(str(a["balance"])) for a in tb["accounts"] if a["code"] == code), Decimal("0"))
        self.assertEqual(bal(first, "1200"), Decimal("600.00"))
        self.assertEqual(bal(second, "1200"), Decimal("0.00"))
        self.assertEqual(bal(first, "1200") + bal(second, "1200"), shop)  # the branches add up to the shop
        # the opening cash the owner stated reaches both branches, so neither reads 0 against the shop's 1,000
        self.assertEqual(bal(first, "1000") + bal(second, "1000"), Decimal("1000.00"))
        self.assertNotEqual(bal(first, "3000"), Decimal("0.00"))
        self.assertTrue(first["balanced"])
        self.assertTrue(second["balanced"])

    # 6. the warning reaches the dashboard -------------------------------------------------------------------------
    def test_the_warning_is_on_the_dashboard_until_it_is_settled(self):
        self.opening(**{"1200": 2000})
        alerts.scan_alerts(self.db)
        notes = self.db.query(Notification).filter(Notification.category == "opening_stock").all()
        self.assertTrue(notes, "the opening stock warning has to reach the dashboard, not only the opening screen")
        text = f"{notes[0].title_en} {notes[0].message_en} {notes[0].title_ar} {notes[0].message_ar}"
        self.assertIn("2,000.00", text)
        self.assertIn("٢٬٠٠٠٫٠٠", text)


if __name__ == "__main__":
    unittest.main()
