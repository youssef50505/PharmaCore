"""Reorder velocity must read a past sale with the pack it was sold under, not today's pack.

`_daily_sales` turns a tablet line into boxes to report boxes sold per day. It divided by the medicine's live
strips x tablets, so correcting a pack after the sale silently rescaled every past tablet sale of that medicine: a
3x10 medicine with one completed invoice of 30 tablets reads 0.0333 boxes a day, and after the pack is corrected to
5x10 the same unchanged sale reads 0.02 - a 40% understatement of demand, moving avg_daily_sales, days_of_cover and
the suggested order with it.

SaleItem.tablets_per_box records the pack the line was sold under (0066), the same rule returns_service._unit_tablets
and unit_cost_share already use. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_velocity_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'v.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.inventory.stock_service import VELOCITY_DAYS, _daily_sales  # noqa: E402


class ReorderVelocityPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            branch = Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            user = User(username="cash", full_name_en="Cash", full_name_ar="ك", password_hash="x", role="cashier",
                        branch_id=branch.id)
            db.add(user)
            db.commit()
            cls.branch_id, cls.user_id = branch.id, user.id
        finally:
            db.close()

    def make(self, tag, tablet_qty=30, line_pack=30, strips=3, tablets=10, unit="tablet", qty=None):
        """A medicine packed `strips` x `tablets` and one completed invoice sold under `line_pack` tablets a box
        (0 = a line from before the pack was recorded)."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=2,
                         selling_price=5, min_stock=1, strips_per_box=strips, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            sale = Sale(invoice_number="INV-" + tag, branch_id=self.branch_id, cashier_id=self.user_id,
                        subtotal=5, total_amount=5, status="completed", created_at=clock.now() - timedelta(days=1))
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=m.id, medicine_name_en=tag, quantity=qty or tablet_qty,
                            unit=unit, tablets_per_box=line_pack, tablets_per_strip=tablets, unit_price=5, line_total=5))
            db.commit()
            return m.id
        finally:
            db.close()

    def per_day(self, mid):
        db = SessionLocal()
        try:
            return float(_daily_sales(db, None, clock.today()).get(mid, 0))
        finally:
            db.close()

    def test_a_pack_correction_does_not_rescale_a_past_sale(self):
        """#1247's repro: 30 tablets sold under a 3x10 pack is one box a window, before and after the correction."""
        mid = self.make("VEL-1", tablet_qty=30, line_pack=30, strips=3, tablets=10)
        self.assertEqual(round(self.per_day(mid), 4), round(1 / VELOCITY_DAYS, 4))  # 0.0333 boxes a day
        db = SessionLocal()
        try:  # the owner corrects the pack to 5 x 10
            m = db.query(Medicine).filter(Medicine.id == mid).one()
            m.strips_per_box, m.tablets_per_strip = 5, 10
            db.commit()
        finally:
            db.close()
        after = self.per_day(mid)
        self.assertEqual(round(after, 4), round(1 / VELOCITY_DAYS, 4))  # unchanged: the line's own pack decides
        self.assertNotEqual(round(after, 4), round(30 / 50 / VELOCITY_DAYS, 4))  # not the 0.02 the live pack gives

    def test_a_line_without_its_own_pack_falls_back_to_the_medicine(self):
        """A sale line from before 0066 records no pack: the live pack is the only answer an old row leaves."""
        mid = self.make("VEL-2", tablet_qty=30, line_pack=0, strips=3, tablets=10)
        self.assertEqual(round(self.per_day(mid), 4), round(1 / VELOCITY_DAYS, 4))

    def test_a_box_line_still_counts_one_box_a_line(self):
        mid = self.make("VEL-3", unit="box", qty=2, line_pack=30, strips=3, tablets=10)
        self.assertEqual(round(self.per_day(mid), 4), round(2 / VELOCITY_DAYS, 4))


if __name__ == "__main__":
    unittest.main()
