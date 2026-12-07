"""Every seeded purchase order that says it received stock has the movements that brought it in.

The demo seed wrote `quantity_received` straight onto the order item with no `purchase` movement behind it, so
`PO-2026-0101` claimed 100 + 73 boxes the ledger had never seen: the stock ledger, the stocktake, the valuation and
the order each reported a different shelf inside the same demo database, and the order could not show the lots it
said it took in (#1871). The seed now records the receipt the way the receive screen does, the lot it arrived in and
the movement that put it there. These tests hold every seeded order to that, not only the one that was reported.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seed_po_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedpo.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.stock import tablets_per_box  # noqa: E402


class SeededReceiptsMatchTheLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)

    def _received_order(self, db):
        po = (
            db.query(PurchaseOrder)
            .filter(PurchaseOrder.status == "received")
            .order_by(PurchaseOrder.id)
            .first()
        )
        self.assertIsNotNone(po, "the seed has no received purchase order")
        return po

    def test_every_received_line_has_movements_that_add_up_to_it(self):
        """One line anywhere in the seed whose movements do not equal what it received fails the whole seed."""
        with SessionLocal() as db:
            orders = db.query(PurchaseOrder).all()
            self.assertTrue(orders, "the seed has no purchase orders")
            received_lines = 0
            for po in orders:
                for item in po.items:
                    med = db.get(Medicine, item.medicine_id)
                    upb = tablets_per_box(med)
                    in_ledger = (
                        db.query(func.coalesce(func.sum(StockMovement.quantity_change), 0))
                        .filter(
                            StockMovement.reference_type == "PO",
                            StockMovement.reference_id == po.id,
                            StockMovement.movement_type == "purchase",
                            StockMovement.medicine_id == item.medicine_id,
                        )
                        .scalar()
                    )
                    self.assertEqual(
                        in_ledger,
                        item.quantity_received * upb,
                        f"{po.po_number} {med.name_en}: the ledger has {in_ledger} tablets in, "
                        f"the line received {item.quantity_received} boxes = {item.quantity_received * upb}",
                    )
                    if item.quantity_received:
                        received_lines += 1
            self.assertGreater(received_lines, 0, "no received line in the seed, so the check proved nothing")

    def test_the_received_order_names_lots_that_exist_on_the_shelf(self):
        """The order's batch number is a lot at that branch, it came from this order, and it opened with what the
        order received - the order can name the lot it took in instead of a number nobody stocked."""
        with SessionLocal() as db:
            po = self._received_order(db)
            for item in po.items:
                if not item.quantity_received:
                    continue
                med = db.get(Medicine, item.medicine_id)
                lot = (
                    db.query(MedicineBatch)
                    .filter(
                        MedicineBatch.medicine_id == item.medicine_id,
                        MedicineBatch.branch_id == po.branch_id,
                        MedicineBatch.batch_number == item.batch_number,
                    )
                    .one()
                )
                self.assertEqual(lot.purchase_order_id, po.id, f"{po.po_number} {med.name_en}: lot {lot.batch_number} came from another order")
                self.assertEqual(lot.expiry_date, item.expiry_date, f"{po.po_number} {med.name_en}: the lot and the line disagree on expiry")
                received_in_ledger = (
                    db.query(func.coalesce(func.sum(StockMovement.quantity_change), 0))
                    .filter(
                        StockMovement.batch_id == lot.id,
                        StockMovement.movement_type == "purchase",
                        StockMovement.reference_type == "PO",
                        StockMovement.reference_id == po.id,
                    )
                    .scalar()
                )
                self.assertEqual(received_in_ledger, item.quantity_received * tablets_per_box(med), f"{po.po_number} {med.name_en}: the lot's receipt movement is {received_in_ledger} tablets, the line received {item.quantity_received} boxes")

    def test_every_lot_on_the_shelf_equals_what_the_ledger_says(self):
        """The whole demo database, not one order: each lot holds exactly the tablets its movements brought in and
        took out. A lot with stock and no movement is stock the ledger never received."""
        with SessionLocal() as db:
            lots = db.query(MedicineBatch).order_by(MedicineBatch.id).all()
            self.assertTrue(lots, "the seed created no lots")
            for batch in lots:
                upb = tablets_per_box(batch.medicine)
                in_ledger = (
                    db.query(func.coalesce(func.sum(StockMovement.quantity_change), 0))
                    .filter(StockMovement.batch_id == batch.id)
                    .scalar()
                )
                on_shelf = batch.quantity * upb + (batch.loose_units or 0)
                self.assertEqual(
                    in_ledger,
                    on_shelf,
                    f"lot {batch.batch_number} ({batch.medicine.name_en}, branch {batch.branch_id}): "
                    f"the ledger nets {in_ledger} tablets, the shelf holds {on_shelf}",
                )


if __name__ == "__main__":
    unittest.main()
