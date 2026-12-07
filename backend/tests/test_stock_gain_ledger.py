"""Stock found on the shelf is a gain the books have to show (issue #1516).

The mirror of #1485. An `adjustment_in` put boxes on the shelf and wrote no journal line at all, so 1200 Inventory
held less than the shelf did, and when those boxes were sold the sale credited 1200 for a cost that was never
debited there. Isolated temporary SQLite database, the same quiet one the loss test uses: the seed's own sales and
expenses are wiped so the ledger shows only these tests' rows, and every test reads its own delta because the class
shares that one database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockgain_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'stockgain.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, MedicineBatch, PurchaseOrderItem, Sale, SaleItem, SaleReturn, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StockGainLedgerTests(unittest.TestCase):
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
        cls.supplier = cls.c.post("/api/suppliers", json={"name_en": "Gain Supplier", "name_ar": "مورد"},
                                  headers=cls.h).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def receive(self, qty, cost, batch_number):
        """Real stock on the shelf and in the books at the price paid, so a gain has a cost to be worth."""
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

    def books(self):
        day = clock.today().isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h).json()
        self.assertTrue(tb["balanced"])
        return {a["code"]: a for a in tb["accounts"]}

    def amount(self, accounts, code, side):
        """An account with no activity is not in the trial balance at all, so an absent figure is a zero."""
        return Decimal(str(accounts.get(code, {}).get(side, 0)))

    def journal_lines(self, memo_part):
        day = clock.today().isoformat()
        j = self.c.get(f"/api/ledger/journal?date_from={day}&date_to={day}", headers=self.h).json()
        return [[(ln["account"], Decimal(str(ln["debit"])), Decimal(str(ln["credit"]))) for ln in e["lines"]]
                for e in j["entries"] if memo_part in e["memo"]]

    def test_stock_found_on_the_shelf_debits_inventory_and_credits_other_expenses(self):
        """#1516: five boxes found at 50.00 each: 1200 gains 250.00 and 6900 carries a 250.00 credit."""
        batch_id = self.receive(10, 50.0, "GAIN-B1")
        before = self.books()

        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "batch_id": batch_id, "branch_id": self.branch,
                              "movement_type": "adjustment_in", "quantity": 5, "reason": "found on the shelf"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["new_quantity"], 15)

        after = self.books()
        # 250.00 of stock found at the batch's own cost of 50.00 a box: the shelf gained it, so the books do too
        self.assertEqual(self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"),
                         Decimal("250.00"))
        self.assertEqual(self.amount(after, "6900", "credit") - self.amount(before, "6900", "credit"),
                         Decimal("250.00"))
        self.assertEqual(self.amount(after, "6900", "debit"), self.amount(before, "6900", "debit"))
        # no money account moved: nothing was paid for stock that was already ours
        self.assertEqual(self.amount(after, "1010", "debit"), self.amount(before, "1010", "debit"))
        self.assertEqual(self.amount(after, "1000", "debit"), self.amount(before, "1000", "debit"))
        entry = [lines for lines in self.journal_lines("Stock adjustment in") if lines]
        self.assertEqual(entry[-1], [("1200", Decimal("250.00"), Decimal("0")),
                                     ("6900", Decimal("0"), Decimal("250.00"))])

    def test_the_gain_is_worth_what_the_movement_was_stamped_with(self):
        """The figure comes from the movement's own cost stamp, so a later pack or price edit cannot reinterpret it."""
        batch_id = self.receive(4, 32.5, "GAIN-B2")
        before = self.books()
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "batch_id": batch_id, "branch_id": self.branch,
                              "movement_type": "adjustment_in", "quantity": 2, "reason": "found"})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            movement = (db.query(StockMovement).filter(StockMovement.movement_type == "adjustment_in")
                        .order_by(StockMovement.id.desc()).first())
            stamped = Decimal(str(movement.unit_cost_per_tablet)) * Decimal(str(movement.quantity_change))
        after = self.books()
        gain = self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance")
        self.assertEqual(gain, Decimal("65.00"))  # two boxes at 32.50
        self.assertEqual(gain, stamped.quantize(Decimal("0.01")))
        self.assertEqual(self.amount(after, "6900", "credit") - self.amount(before, "6900", "credit"),
                         Decimal("65.00"))

    def test_a_gain_and_a_loss_in_the_same_month_net_on_the_same_account(self):
        """A loss and a gain both land on 6900, so the month's other expenses show the net of the two."""
        batch_id = self.receive(10, 20.0, "GAIN-B3")
        before = self.books()
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "batch_id": batch_id, "branch_id": self.branch,
                              "movement_type": "adjustment_out", "quantity": 3, "reason": "missing"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/inventory/adjust", headers=self.h,
                        json={"medicine_id": 1, "batch_id": batch_id, "branch_id": self.branch,
                              "movement_type": "adjustment_in", "quantity": 1, "reason": "found"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self.books()
        # out 3 x 20.00 = 60.00 lost, in 1 x 20.00 = 20.00 found: a net 40.00 loss on 6900
        self.assertEqual(self.amount(after, "6900", "debit") - self.amount(before, "6900", "debit"),
                         Decimal("60.00"))
        self.assertEqual(self.amount(after, "6900", "credit") - self.amount(before, "6900", "credit"),
                         Decimal("20.00"))
        self.assertEqual(self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"),
                         Decimal("-40.00"))  # 200.00 received, 60.00 out, 20.00 in


if __name__ == "__main__":
    unittest.main()
