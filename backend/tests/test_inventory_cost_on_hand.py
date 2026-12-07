"""What the shelves cost: whole boxes at their purchase price plus the loose tablets of an opened box pro rata.

This is the number account 1200 has to equal. It exists as one function so the balance sheet, the integrity check
and the seed cannot each compute it slightly differently - three versions of "what the stock cost" is how a book
ends up disagreeing with itself.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cost_on_hand_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.shared.services import inventory_cost_on_hand  # noqa: E402


class InventoryCostOnHandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def _cost(self, batches, strips_per_box=10, tablets_per_strip=10):
        """batches: [(quantity, loose_units, purchase_price)] - one medicine, one branch, a batch each."""
        db = SessionLocal()
        try:
            db.query(MedicineBatch).delete()
            db.query(Medicine).delete()
            branch = db.query(Branch).first() or Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            med = Medicine(name_en="Costed", name_ar="مكلف", barcode="COST1", purchase_price=10, selling_price=20,
                           min_stock=0, strips_per_box=strips_per_box, tablets_per_strip=tablets_per_strip)
            db.add(med)
            db.flush()
            for quantity, loose, price in batches:
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number=f"B{quantity}-{loose}",
                                     quantity=quantity, loose_units=loose, initial_quantity=max(quantity, 1),
                                     purchase_price=price,
                                     expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            return inventory_cost_on_hand(db)
        finally:
            db.close()

    def test_whole_boxes_at_their_purchase_price(self):
        self.assertEqual(self._cost([(3, 0, 10)]), Decimal("30"))

    def test_an_opened_box_counts_its_loose_tablets_pro_rata(self):
        # 2 sealed boxes at 10.00 plus 10 of the 100 tablets in an opened box: 20 + 1.00
        self.assertEqual(self._cost([(2, 10, 10)]), Decimal("21"))

    def test_a_batch_with_nothing_left_costs_nothing(self):
        self.assertEqual(self._cost([(0, 0, 10), (1, 0, 10)]), Decimal("10"))

    def test_the_sum_is_rounded_to_the_piastre(self):
        # three boxes at 0.10 is 0.30 in the books; the database sum answers 0.30000000000000004
        self.assertEqual(self._cost([(3, 0, 0.1)]), Decimal("0.30"))

    def test_an_empty_shelf_costs_zero(self):
        self.assertEqual(self._cost([]), Decimal("0"))


if __name__ == "__main__":
    unittest.main()
