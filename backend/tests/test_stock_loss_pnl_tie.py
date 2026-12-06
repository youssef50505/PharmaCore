"""Every stock movement type ties the ledger and the profit and loss: the delta of one is the delta of the other.

A manual adjustment or a stocktake used to reach the shelf and the ledger (6900) but never the profit and loss, so a
month's profit was overstated by every write-off (#1561). The loss is now read from the same ledger entries, and this
test walks the movement types that move stock value, asserting that neither figure moves without the other.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_losspnl_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'loss_pnl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, Expense, MedicineBatch, PurchaseOrderItem, Sale, SaleItem, SaleReturn, StockMovement,
)
from app.modules.platform.seed import seed_database  # noqa: E402


class StockLossPnlTieTests(unittest.TestCase):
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
        cls.supplier = cls.c.post("/api/suppliers", json={"name_en": "Tie Supplier", "name_ar": "مورد التسوية"},
                                  headers=cls.h).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def receive(self, qty, cost, batch_number):
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": self.supplier, "branch_id": self.branch,
                              "items": [{"medicine_id": 1, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        with SessionLocal() as db:
            item_id = db.query(PurchaseOrderItem.id).filter(PurchaseOrderItem.purchase_order_id == po_id).first()[0]
        r = self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h,
                        json={"items": [{"item_id": item_id, "quantity_received": qty, "batch_number": batch_number,
                                         "expiry_date": (clock.today() + timedelta(days=365)).isoformat()}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            return db.query(MedicineBatch).filter(MedicineBatch.batch_number == batch_number).first().id

    def pnl(self) -> Decimal:
        r = self.c.get("/api/reports/profit-loss", headers=self.h, params={"month": clock.today().strftime("%Y-%m")})
        self.assertEqual(r.status_code, 200, r.text)
        return Decimal(str(r.json()["info"]["net_profit_before_estimated_payroll"]))

    def ledger(self) -> Decimal:
        day = clock.today().isoformat()
        r = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return Decimal(str(r.json()["net_income"]))

    def ties(self, label, action):
        """Run one movement and require the ledger and the profit and loss to move by the same amount."""
        pnl_before, ledger_before = self.pnl(), self.ledger()
        action()
        pnl_after, ledger_after = self.pnl(), self.ledger()
        self.assertEqual(pnl_after - pnl_before, ledger_after - ledger_before,
                         f"{label}: the profit and loss moved {pnl_after - pnl_before} and the ledger {ledger_after - ledger_before}")
        return pnl_after - pnl_before

    def test_every_movement_type_ties_the_ledger_and_the_profit_and_loss(self):
        batch = self.receive(10, 50.0, "TIE-B1")

        def adjust(movement_type, qty, reason):
            r = self.c.post("/api/inventory/adjust", headers=self.h,
                            json={"medicine_id": 1, "branch_id": self.branch, "batch_id": batch,
                                  "movement_type": movement_type, "quantity": qty, "reason": reason})
            self.assertEqual(r.status_code, 200, r.text)

        def stocktake(counted):
            r = self.c.post("/api/inventory/stocktake", headers=self.h,
                            json=[{"batch_id": batch, "physical_quantity": counted, "reason": "counted"}])
            self.assertEqual(r.status_code, 200, r.text)

        # a purchase puts stock and its value on the shelf without touching profit on either side
        self.assertEqual(self.ties("purchase receipt", lambda: self.receive(5, 50.0, "TIE-B2")), Decimal("0.00"))
        # stock lost by a manual adjustment: the shelf loses 100 and the month's profit loses 100
        self.assertEqual(self.ties("adjustment out", lambda: adjust("adjustment_out", 2, "broken")), Decimal("-100.00"))
        # stock found on the shelf: valued at the cost stamp of the batch it lands on, and the two figures still move
        # together (a batch with no cost stamp carries no value, so this one adds nothing to either)
        self.assertEqual(self.ties("adjustment in", lambda: adjust("adjustment_in", 1, "found")), Decimal("0.00"))
        # the shelf holds 10 - 2 + 1 = 9 boxes: a count of 8 is short by one, then a count of 9 is over by one again
        self.assertEqual(self.ties("stocktake short", lambda: stocktake(8)), Decimal("-50.00"))
        self.assertEqual(self.ties("stocktake over", lambda: stocktake(9)), Decimal("50.00"))
