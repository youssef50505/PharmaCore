"""Every seeded batch's stock is the sum of its own movements, or the item card cannot agree with the shelf (#2190).

The item card is built from stock movements alone (`inventory/ledger_report.py:56` takes the opening as the sum of
`quantity_change` before the period). The seed set batch quantities directly and wrote movements for a different
subset, so on a fresh demo database 20 of 20 medicines disagreed with the shelf and 12 closed negative.

This is the acceptance rule for the fix: build the stock movement-first, and this ties by construction. It is not a
tolerance - a batch whose quantity is not what its movements say is stock nobody can explain.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seedtie_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tie.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.models import Medicine, MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pack_cost import tablets_per_box  # noqa: E402


class SeedStockMovementTieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()

    def test_every_seeded_medicine_holds_what_its_movements_say(self):
        db = SessionLocal()
        try:
            rows = []
            for med in db.query(Medicine).all():
                tpb = tablets_per_box(med)
                shelf = sum((b.quantity or 0) * tpb + (b.loose_units or 0)
                            for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id).all())
                moved = sum((m.quantity_change or 0)
                            for m in db.query(StockMovement).filter(StockMovement.medicine_id == med.id).all())
                rows.append((med.name_en, shelf, moved, shelf - moved))
        finally:
            db.close()
        wrong = [r for r in rows if r[3] != 0]
        self.assertEqual([], wrong, f"{len(wrong)} of {len(rows)} seeded medicines hold a stock their movements do "
                                    f"not explain (name, shelf tablets, movement tablets, difference): {wrong}")

    def test_panadol_extra_ties_at_the_numbers_written_here(self):
        """The figure is written as a literal, not recomputed from the source that is meant to prove it (#2190).

        Panadol Extra, fresh demo database: the shelf holds 1776 tablets, the opening movements carry 2016, the
        seeded sales take 240 back off, and every movement summed is 1776. The opening is not 1776 because the seeded
        sales are real history: they are on the card, and the card lands on the shelf only because of them."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.name_en == "Panadol Extra").first()
            tpb = tablets_per_box(med)
            shelf = sum((b.quantity or 0) * tpb + (b.loose_units or 0)
                        for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id).all())
            by_type = dict(db.query(StockMovement.movement_type, func.sum(StockMovement.quantity_change))
                           .filter(StockMovement.medicine_id == med.id)
                           .group_by(StockMovement.movement_type).all())
        finally:
            db.close()
        self.assertEqual(24, tpb)
        self.assertEqual(1776, shelf, "the shelf moved: the seed's stock plan changed")
        self.assertEqual(2016, by_type.get("purchase"), "the opening movements do not carry what the sale took plus the shelf")
        self.assertEqual(-240, by_type.get("sale"), "the seeded sales' own movements changed")
        self.assertEqual(1776, sum(by_type.values()), "the card does not land on the shelf")


if __name__ == "__main__":
    unittest.main()
