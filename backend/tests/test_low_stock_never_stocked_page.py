"""#1350: the catalogue list and the low-stock bell answer the same question about a never-stocked medicine.

#188 settled the bell: a medicine with no batch rows must not raise a low-stock alert, because a catalogue import of
tens of thousands of items would flood it (pinned by test_alerts_never_stocked.py). The medicines page decided from
the medicine row instead, so after an import every imported item came back from
/api/medicines?low_stock_only=true, and the medicine detail screen carried the low-stock flag too.

The rule now is the bell's rule on both surfaces: a medicine that has never had a batch row is not low stock. A
medicine that had stock and is now empty still is, because batch rows are never hard-deleted.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_neverstocked_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ns.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.catalog import medicines_service  # noqa: E402
from app.modules.inventory.stock_service import reorder_suggestions  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402
from app.shared.services import serialize_medicine  # noqa: E402


class _Admin:
    role = "admin"
    id = 1
    branch_id = None


class NeverStockedPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add_all([Branch(name_en="A", name_ar="أ", code="NA"), Branch(name_en="B", name_ar="ب", code="NB")])
        db.flush()
        t = clock.today()

        def med(name, min_stock=5):
            m = Medicine(name_en=name, name_ar=name, barcode=name, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=20, min_stock=min_stock, strips_per_box=1, tablets_per_strip=10)
            db.add(m)
            db.flush()
            return m

        # imported catalogue item, never purchased: no batch rows at all, minimum set
        cls.never = med("NEVER").id
        # had stock and is now empty: still low (batch rows are never hard-deleted)
        emptied = med("EMPTIED")
        db.add(MedicineBatch(medicine_id=emptied.id, branch_id=1, batch_number="E-1", expiry_date=t + timedelta(days=200),
                             quantity=0, loose_units=0, initial_quantity=5, purchase_price=10, selling_price=20, status="active"))
        cls.emptied = emptied.id
        # below its minimum with real stock on the shelf
        low = med("LOW")
        db.add(MedicineBatch(medicine_id=low.id, branch_id=1, batch_number="L-1", expiry_date=t + timedelta(days=200),
                             quantity=2, initial_quantity=2, purchase_price=10, selling_price=20, status="active"))
        cls.low = low.id
        # plenty
        plenty = med("PLENTY")
        db.add(MedicineBatch(medicine_id=plenty.id, branch_id=1, batch_number="P-1", expiry_date=t + timedelta(days=200),
                             quantity=50, initial_quantity=50, purchase_price=10, selling_price=20, status="active"))
        # batches exist, but only in branch 2
        cls.other_branch = med("OTHERBRANCH").id
        db.add(MedicineBatch(medicine_id=cls.other_branch, branch_id=2, batch_number="O-1", expiry_date=t + timedelta(days=200),
                             quantity=50, initial_quantity=50, purchase_price=10, selling_price=20, status="active"))
        db.commit()
        db.close()

    def names(self, branch_id=None):
        db = SessionLocal()
        try:
            items, total = medicines_service.list_medicines(db, _Admin(), low_stock_only=True, branch_id=branch_id, limit=100)
        finally:
            db.close()
        self.assertEqual(total, len(items))
        return sorted(i["name_en"] for i in items)

    def test_a_never_stocked_medicine_is_not_in_the_low_stock_list(self):
        self.assertNotIn("NEVER", self.names())

    def test_a_never_stocked_medicine_carries_no_low_stock_flag(self):
        db = SessionLocal()
        try:
            row = serialize_medicine(db.get(Medicine, self.never), None)
        finally:
            db.close()
        self.assertFalse(row["is_low_stock"], row)
        self.assertEqual(row["available_tablets"], 0, row)

    def test_the_list_still_carries_the_medicines_that_are_really_low(self):
        # an emptied medicine and one below its minimum stay, so the fix did not just empty the list
        self.assertEqual(self.names(), ["EMPTIED", "LOW"])

    def test_a_medicine_with_batches_only_in_another_branch_is_not_low_here(self):
        db = SessionLocal()
        try:
            row = serialize_medicine(db.get(Medicine, self.other_branch), 1)
        finally:
            db.close()
        self.assertFalse(row["is_low_stock"], row)
        self.assertNotIn("OTHERBRANCH", self.names(branch_id=1))

    def test_the_reorder_list_does_not_suggest_a_never_stocked_medicine(self):
        """A medicine with no batch rows has no sales history, so a suggestion for it cannot be demand-driven;
        after a catalogue import the list would otherwise be the whole catalogue."""
        db = SessionLocal()
        try:
            rows = reorder_suggestions(db, None, clock.today())
        finally:
            db.close()
        names = sorted(r["name_en"] for r in rows)
        self.assertNotIn("NEVER", names)
        self.assertIn("LOW", names)   # a medicine below its minimum with real stock stays, so the list is not empty

    def test_the_bell_and_the_page_agree(self):
        db = SessionLocal()
        try:
            db.query(Notification).delete()
            db.commit()
            scan_alerts(db)
            messages = " ".join((n.message_en or "") + " " + (n.message_ar or "") for n in db.query(Notification).all())
        finally:
            db.close()
        self.assertNotIn("NEVER", messages)
        self.assertNotIn("NEVER", self.names())


if __name__ == "__main__":
    unittest.main()
