"""A stock movement is priced from the best record that exists, and a row that cannot be priced is counted (#2542).

The rule: the movement's own cost stamp first, then the batch it points at, and when neither exists the valuation says
so instead of reading the row as nothing. Before this, `_movement_value` returned zero for every unstamped row, so an
unstamped movement left inventory overstated with no warning and no name attached to it.

Every figure here is a delta on what the records already held, never an absolute total: the demo shop's own numbers
move whenever the seed does, and a test that pins them breaks for the wrong reason.
"""
import os
import sys
import tempfile
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_val2542_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'val.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, Expense, Medicine, MedicineBatch, Notification, OpeningBalance, PartyOpeningBalance, PurchaseOrderItem,
    Sale, SaleItem, SaleReturn, StockMovement,
)
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StockValuationBatchFallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement, OpeningBalance, Notification,
                          PartyOpeningBalance):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            for b in db.query(MedicineBatch).all():  # the seed's batches keep their rows but hold no stock
                b.quantity, b.loose_units = 0, 0
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            # 2 strips of 10: twenty tablets in a box, so a box price divides into a clean per-tablet cost
            med = Medicine(name_en="VAL-2542", name_ar="VAL-2542", barcode="VAL-2542", purchase_price=100,
                           selling_price=120, min_stock=0, strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers -------------------------------------------------------------------------------------------------
    def a_batch(self, box_price) -> int:
        with SessionLocal() as db:
            b = MedicineBatch(medicine_id=self.med_id, branch_id=self.branch,
                              batch_number=f"V-{uuid.uuid4().hex[:8]}", quantity=0, initial_quantity=0,
                              purchase_price=box_price, selling_price=120,
                              expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(b)
            db.commit()
            return b.id

    def a_movement(self, quantity, *, stamp=None, unit_cost=None, units_per_box=20, batch_id=None):
        with SessionLocal() as db:
            db.add(StockMovement(medicine_id=self.med_id, batch_id=batch_id, branch_id=self.branch,
                                 movement_type="adjustment_out", quantity_change=quantity,
                                 units_per_box=units_per_box, unit_cost=unit_cost, unit_cost_per_tablet=stamp,
                                 cost_basis="tablet" if stamp is not None else None,
                                 reference_type="ADJUSTMENT", reference_id=1, reason="test", user_id=1,
                                 created_at=clock.now()))
            db.commit()

    def detail(self) -> dict:
        with SessionLocal() as db:
            return ledger.stock_value_detail(db, clock.today())

    # tests ---------------------------------------------------------------------------------------------------
    def test_a_movement_with_no_stamp_is_priced_from_its_batch(self):
        """Five tablets out of a lot bought at 100.00 a box of twenty is 25.00, from the batch, not a zero."""
        before = self.detail()
        batch_id = self.a_batch(box_price=100)
        self.a_movement(-5, batch_id=batch_id)
        after = self.detail()
        self.assertEqual(Decimal(str(after["value"])) - Decimal(str(before["value"])), Decimal("-25.00"))
        self.assertEqual(after["unpriced_rows"], before["unpriced_rows"])

    def test_a_row_with_neither_stamp_nor_batch_is_counted_and_named(self):
        """Seven tablets with nothing behind them are not a zero: they are one row and seven tablets the total omits."""
        before = self.detail()
        self.a_movement(-7)
        after = self.detail()
        self.assertEqual(Decimal(str(after["value"])), Decimal(str(before["value"])))
        self.assertEqual(after["unpriced_rows"], before["unpriced_rows"] + 1)
        self.assertEqual(after["unpriced_quantity"], before["unpriced_quantity"] + 7)

    def test_the_stamp_wins_over_the_batch(self):
        """A stamped row keeps its own price even when the batch says something else: 5.00 a tablet, not 300 a box."""
        before = self.detail()
        batch_id = self.a_batch(box_price=300)  # 15.00 a tablet if the batch were used
        self.a_movement(-5, stamp=Decimal("5"), batch_id=batch_id)
        after = self.detail()
        self.assertEqual(Decimal(str(after["value"])) - Decimal(str(before["value"])), Decimal("-25.00"))

    def test_the_balance_sheet_carries_the_count_and_names_it(self):
        """The stock line says how many rows it could not value, and a warning names the rows and their tablets."""
        self.a_movement(-3)
        sheet = self.c.get(f"/api/ledger/balance-sheet?as_of={clock.today().isoformat()}", headers=self.h).json()
        rec = sheet["stock_reconciliation"]
        self.assertGreaterEqual(rec["unpriced_rows"], 1)
        self.assertGreaterEqual(rec["unpriced_quantity"], 3)
        codes = [w["code"] for w in sheet["warnings"]]
        self.assertIn("inventory_unpriced", codes)
        warning = next(w for w in sheet["warnings"] if w["code"] == "inventory_unpriced")
        self.assertIn(f"{rec['unpriced_rows']} stock movement(s)", warning["message_en"])
        self.assertIn("tablet(s)", warning["message_en"])
        self.assertTrue(warning["message_ar"])


if __name__ == "__main__":
    unittest.main()
