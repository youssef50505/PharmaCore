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


if __name__ == "__main__":
    unittest.main()
