"""The inventory account must reconcile to the shelf the batches describe (#2078).

The ledger read receipts only when they were tied to a purchase order. On the demo seed every receiving movement
carries reference_type "PO" and no reference_id, so all fifty were dropped from the sum while the sales kept
crediting 1200: the account read a real negative position against a full shelf, and the balance sheet showed it as
negative stock even though not one batch was negative. Nothing caught it, because the integrity check compares
invoice lines against sale movements and never compares 1200 against the batches.

The assertion is the reconciliation, not a figure: the account has to equal what the batches are worth (quantity
times cost), so a change to the seed moves both sides together and the test still means the same thing.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invrec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'invrec.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InventoryReconcilesToTheShelf(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}

    def inventory_balance(self) -> Decimal:
        tb = self.c.get("/api/ledger/trial-balance",
                        # the endpoint refuses a window longer than two years, and the seed sits inside this one
                        params={"date_from": (clock.today() - timedelta(days=729)).isoformat(),
                                "date_to": clock.today().isoformat()},
                        headers=self.h).json()
        row = next(a for a in tb["accounts"] if a["code"] == "1200")
        return Decimal(str(row["balance"]))

    def shelf_value(self) -> Decimal:
        with SessionLocal() as db:
            return sum((Decimal(b.quantity or 0) * Decimal(b.purchase_price or 0)
                        for b in db.query(MedicineBatch).all()), Decimal("0"))

    def test_the_inventory_account_equals_what_the_batches_are_worth(self):
        shelf, book = self.shelf_value(), self.inventory_balance()
        self.assertNotEqual(Decimal("0"), shelf, "the seed holds no stock: an empty shelf would pass this for nothing")
        # Each movement is rounded to the piastre on its own while the shelf product is exact, so a receipt row can
        # leave less than a pound of drift over fifty rows. A missing receipt is six figures, never a piastre.
        self.assertLessEqual(abs(book - shelf), Decimal("1.00"),
                             f"the inventory account reads {book} against a shelf worth {shelf}, "
                             f"a difference of {book - shelf}")

    def test_a_receipt_with_no_reference_at_all_reaches_the_inventory_account(self):
        """The shape a quick import writes tomorrow: goods on the shelf, no order behind them."""
        before = self.inventory_balance()
        with SessionLocal() as db:
            batch = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            movement = StockMovement(medicine_id=batch.medicine_id, batch_id=batch.id, branch_id=batch.branch_id,
                                     movement_type="purchase", quantity_change=7,
                                     units_per_box=None,
                                     unit_cost_per_tablet=Decimal("12.50"),
                                     reference_type=None, reference_id=None, reason="quick import, no order")
            db.add(movement)
            db.commit()
            movement_id = movement.id
        try:
            after = self.inventory_balance()
            # seven units at twelve pounds fifty is eighty-seven pounds fifty, written here by hand
            self.assertEqual(Decimal("87.50"), after - before,
                             f"a receipt with no order behind it moved 1200 by {after - before}, not 87.50")
        finally:
            with SessionLocal() as db:
                db.query(StockMovement).filter(StockMovement.id == movement_id).delete()
                db.commit()


if __name__ == "__main__":
    unittest.main()
