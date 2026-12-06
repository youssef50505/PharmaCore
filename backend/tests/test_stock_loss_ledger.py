"""A stock write-off is not a payment: it must credit inventory, not a money account (issue #1478).

A damaged box or a disposed expired batch is money that left the shelf, never the drawer or the bank. The expense
row carried `payment_method="internal"`, which the ledger used to send to 1010 Bank and cards: the bank lost money
it never paid, and 1200 Inventory kept stock the pharmacy no longer had. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockloss_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'stockloss.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch,
    Expense,
    MedicineBatch,
    PurchaseOrderItem,
    Sale,
    SaleItem,
    SaleReturn,
    StockMovement,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import money_round  # noqa: E402


class StockLossLedgerTests(unittest.TestCase):
    """A quiet database: the seed's own sales and expenses are wiped, so the ledger shows only this test's rows."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 0}, headers=cls.h)
        cls.supplier = cls.c.post("/api/suppliers", json={"name_en": "Loss Supplier", "name_ar": "مورد التوالف"},
                                  headers=cls.h).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def receive(self, qty, cost, batch_number):
        """A received order puts real stock on the shelf, and 1200 in the books, at the price paid."""
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": self.supplier, "branch_id": self.branch,
                              "items": [{"medicine_id": 1, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        with SessionLocal() as db:
            item_id = db.query(PurchaseOrderItem.id).filter(PurchaseOrderItem.purchase_order_id == po_id).first()[0]
        expiry = (clock.today() + timedelta(days=365)).isoformat()
        r = self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h,
                        json={"items": [{"item_id": item_id, "quantity_received": qty,
                                         "batch_number": batch_number, "expiry_date": expiry}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            return db.query(MedicineBatch).filter(MedicineBatch.batch_number == batch_number).first().id

    def books(self, day=None):
        day = (day or clock.today()).isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h).json()
        self.assertTrue(tb["balanced"])
        return {a["code"]: a for a in tb["accounts"]}, tb

    def journal_lines(self, memo_part):
        day = clock.today().isoformat()
        j = self.c.get(f"/api/ledger/journal?date_from={day}&date_to={day}", headers=self.h).json()
        return [[(ln["account"], Decimal(str(ln["debit"])), Decimal(str(ln["credit"]))) for ln in e["lines"]]
                for e in j["entries"] if memo_part in e["memo"]]

    def test_a_damage_write_off_credits_inventory_and_no_money_account(self):
        batch_id = self.receive(10, 50.0, "LOSS-B1")
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "branch_id": self.branch, "movement_type": "damage",
                              "quantity": 1, "reason": "dropped"})
        self.assertEqual(r.status_code, 200, r.text)
        accounts, _tb = self.books()
        # 500.00 received, 52.00 written off at the batch's own cost: inventory holds 448.00, as the shelf does
        self.assertEqual(Decimal(str(accounts["1200"]["balance"])), Decimal("448.00"))
        self.assertEqual(Decimal(str(accounts["6900"]["debit"])), Decimal("52.00"))
        self.assertEqual(Decimal(str(accounts["1010"]["debit"])), Decimal("0.00"))  # no money moved
        entry = self.journal_lines("stock loss")
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0], [("6900", Decimal("52.00"), Decimal("0")), ("1200", Decimal("0"), Decimal("52.00"))])

    def test_a_disposed_expired_batch_credits_inventory_too(self):
        batch_id = self.receive(4, 25.0, "LOSS-B2")
        r = self.c.post(f"/api/expirations/{batch_id}/action?action=dispose&reason=expired", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        accounts, _tb = self.books()
        self.assertEqual(Decimal(str(accounts["1200"]["balance"])), Decimal("448.00"))  # 100 in, 100 out
        entry = self.journal_lines("stock loss")
        self.assertTrue(any(lines == [("6900", Decimal("100.00"), Decimal("0")),
                                      ("1200", Decimal("0"), Decimal("100.00"))] for lines in entry), entry)

    def movement_value(self, movement_type, since_id=0):
        """What the stock movements of this kind were worth, read from each one's own batch price.

        The adjust endpoint takes no batch: it deducts by FEFO from whatever lots that medicine has, so a test that
        assumes its own batch is the one that moved is wrong. The value is quantity_change (tablets) times the batch's
        purchase price per box over the pack, and it must agree with the stamp the movement itself carries."""
        with SessionLocal() as db:
            total = Decimal("0")
            rows = db.query(StockMovement).filter(StockMovement.movement_type == movement_type,
                                                  StockMovement.id > since_id).all()
            for m in rows:
                batch = db.query(MedicineBatch).filter(MedicineBatch.id == m.batch_id).first()
                pack = Decimal(str(m.units_per_box or 1))
                total += Decimal(str(m.quantity_change)) * Decimal(str(batch.purchase_price)) / pack
                self.assertEqual(Decimal(str(m.unit_cost_per_tablet)),
                                 (Decimal(str(batch.purchase_price)) / pack).quantize(Decimal("0.01")),
                                 f"movement #{m.id} cost stamp disagrees with its batch")
            return money_round(total), len(rows)

    def last_movement_id(self):
        with SessionLocal() as db:
            row = db.query(func.max(StockMovement.id)).first()
            return row[0] or 0

    def test_an_adjustment_out_reaches_the_ledger_as_a_stock_loss(self):
        """#1485: a manual adjustment out moved the shelf and nothing else - no expense row, no journal line."""
        self.receive(6, 30.0, "LOSS-B3")
        before, _ = self.books()
        mark = self.last_movement_id()
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "branch_id": self.branch, "movement_type": "adjustment_out",
                              "quantity": 2, "reason": "missing from shelf"})
        self.assertEqual(r.status_code, 200, r.text)
        signed, count = self.movement_value("adjustment_out", mark)
        self.assertEqual(count, 1)
        loss = -signed  # quantity_change is negative when stock leaves, so the loss is its magnitude
        self.assertGreater(loss, Decimal("0"))
        after, tb = self.books()
        self.assertTrue(tb["balanced"])
        self.assertEqual(Decimal(str(after["1200"]["balance"])), Decimal(str(before["1200"]["balance"])) - loss)
        self.assertEqual(Decimal(str(after["6900"]["debit"])), Decimal(str(before["6900"]["debit"])) + loss)
        self.assertEqual(Decimal(str(after["1010"]["debit"])), Decimal(str(before["1010"]["debit"])))  # no money moved
        self.assertTrue([lines for lines in self.journal_lines("Stock adjustment out") if lines])

    def test_a_stocktake_variance_reaches_the_ledger_and_nets_per_session(self):
        """#1485: a count short by two boxes left 104.00 off the shelf with no expense and no journal line."""
        batch_a = self.receive(10, 52.0, "LOSS-B4")
        batch_b = self.receive(10, 52.0, "LOSS-B5")
        with SessionLocal() as db:
            qty_a = db.query(MedicineBatch).filter(MedicineBatch.id == batch_a).first().quantity
            qty_b = db.query(MedicineBatch).filter(MedicineBatch.id == batch_b).first().quantity
        before, _ = self.books()
        mark = self.last_movement_id()
        r = self.c.post("/api/inventory/stocktake", headers=self.h,
                        json=[{"batch_id": batch_a, "physical_quantity": qty_a - 2, "reason": "counted short"},
                              {"batch_id": batch_b, "physical_quantity": qty_b + 1, "reason": "found"}])
        self.assertEqual(r.status_code, 200, r.text)
        net, count = self.movement_value("stocktake", mark)
        self.assertEqual(count, 2)  # two batches moved in one session
        self.assertLess(net, Decimal("0"))  # short two, over one: a net loss of one box
        after, tb = self.books()
        self.assertTrue(tb["balanced"])
        self.assertEqual(Decimal(str(after["1200"]["balance"])), Decimal(str(before["1200"]["balance"])) + net)
        self.assertEqual(Decimal(str(after["6900"]["debit"])), Decimal(str(before["6900"]["debit"])) - net)
        # net is negative (a loss): 1200 down by its magnitude, 6900 up by the same
        stocktake = [lines for lines in self.journal_lines("Stocktake #") if lines]
        self.assertEqual(len(stocktake), 1, stocktake)  # one entry for the session, not one per batch

    def test_the_month_books_each_loss_once(self):
        """Damage (expense path) and an adjustment out (movement path) each land in 6900 exactly once."""
        before, _ = self.books()
        mark = self.last_movement_id()
        loss_entries_before = len([lines for lines in self.journal_lines("stock loss") if lines])
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "branch_id": self.branch, "movement_type": "damage",
                              "quantity": 1, "reason": "crushed"})
        self.assertEqual(r.status_code, 200, r.text)
        after, tb = self.books()
        self.assertTrue(tb["balanced"])
        signed, count = self.movement_value("adjustment_out", mark)
        self.assertEqual((signed, count), (Decimal("0"), 0))  # nothing new came through the movement path
        # 6900 moved by exactly the damage expense, which the ledger books once from the expense row
        with SessionLocal() as db:
            expense = db.query(Expense).filter(Expense.category == "damage_loss").order_by(Expense.id.desc()).first()
            self.assertIsNotNone(expense)
            self.assertEqual(expense.payment_method, "internal")
            amount = Decimal(str(expense.amount))
        self.assertEqual(Decimal(str(after["6900"]["debit"])) - Decimal(str(before["6900"]["debit"])), amount)
        self.assertEqual(Decimal(str(after["1200"]["balance"])), Decimal(str(before["1200"]["balance"])) - amount)
        loss_entries_after = len([lines for lines in self.journal_lines("stock loss") if lines])
        self.assertEqual(loss_entries_after - loss_entries_before, 1)  # the damage, once - not once per path
    def fig(self, accounts, code, field="balance"):
        return Decimal(str(accounts[code][field])) if code in accounts else Decimal("0")

    def test_an_adjustment_in_puts_the_value_on_the_books(self):
        """#1516: stock found on the shelf moved 1200 and 6900 not at all - the mirror of the adjustment out."""
        self.receive(10, 40.0, "LOSS-B6")
        before, _ = self.books()
        mark = self.last_movement_id()
        entries_before = len([lines for lines in self.journal_lines("Stock adjustment in") if lines])
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "branch_id": self.branch, "movement_type": "adjustment_in",
                              "quantity": 2, "reason": "found behind the shelf"})
        self.assertEqual(r.status_code, 200, r.text)
        added, count = self.movement_value("adjustment_in", mark)
        self.assertEqual(count, 1)
        self.assertGreater(added, Decimal("0"))  # quantity_change is positive when stock joins the shelf
        after, tb = self.books()
        self.assertTrue(tb["balanced"])
        self.assertEqual(self.fig(after, "1200"), self.fig(before, "1200") + added)
        # 6900 is an expense account: stock found credits it, so its debit stands and its balance falls by the value
        self.assertEqual(self.fig(after, "6900", "debit"), self.fig(before, "6900", "debit"))
        self.assertEqual(self.fig(after, "6900"), self.fig(before, "6900") - added)
        self.assertEqual(self.fig(after, "1010", "debit"), self.fig(before, "1010", "debit"))  # no money moved
        entries = [lines for lines in self.journal_lines("Stock adjustment in") if lines]
        self.assertEqual(len(entries) - entries_before, 1)
        self.assertEqual(entries[-1], [("1200", added, Decimal("0")), ("6900", Decimal("0"), added)])

    def test_the_month_books_the_stock_variance_once_in_both_directions(self):
        """6900 over the month is the net of the adjustments, each movement booked exactly once (#1516)."""
        self.receive(10, 40.0, "LOSS-B7")
        before, _ = self.books()
        mark = self.last_movement_id()
        entries_before = len([lines for lines in self.journal_lines("Stock adjustment") if lines])
        for movement, qty in (("adjustment_in", 3), ("adjustment_out", 1)):
            r = self.c.post("/api/inventory/adjust", headers=self.h,
                            json={"medicine_id": 1, "branch_id": self.branch, "movement_type": movement,
                                  "quantity": qty, "reason": "counted"})
            self.assertEqual(r.status_code, 200, r.text)
        added, n_in = self.movement_value("adjustment_in", mark)
        removed, n_out = self.movement_value("adjustment_out", mark)
        self.assertEqual((n_in, n_out), (1, 1))
        net = added + removed  # the out movement is negative: that stock left the shelf
        after, tb = self.books()
        self.assertTrue(tb["balanced"])
        entries_after = len([lines for lines in self.journal_lines("Stock adjustment") if lines])
        self.assertEqual(entries_after - entries_before, 2)  # one line per movement, nothing counted twice
        self.assertEqual(self.fig(after, "1200"), self.fig(before, "1200") + net)
        self.assertEqual(self.fig(after, "6900"), self.fig(before, "6900") - net)


if __name__ == "__main__":
    unittest.main()
