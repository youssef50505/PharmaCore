"""low_stock_only is decided in SQL: it must give exactly the medicines the serializer calls low stock
(sellable quantity <= min_stock; expired, non-active and empty batches do not count; a medicine with no batch row at
all is never low, the #188 rule the bell uses too; branch filter applies), page and count correctly, and load only the
requested page."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lowstock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'low.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.catalog import medicines_service  # noqa: E402
from app.shared.services import serialize_medicine  # noqa: E402


class _Admin:
    role = "admin"
    id = 1
    branch_id = 1


class LowStockSqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add_all([Branch(name_en="A", name_ar="أ", code="LA"), Branch(name_en="B", name_ar="ب", code="LB")])
        db.flush()
        t = clock.today()
        specs = [  # (min_stock, [(branch, qty, days_to_expiry, status)])
            (10, []),                                  # no batches at all: never low (#188, #1350)
            (10, [(1, 50, 100, "active")]),            # plenty: not low
            (10, [(1, 10, 100, "active")]),            # exactly min: low
            (10, [(1, 50, -5, "active")]),             # only expired stock: low
            (10, [(1, 50, 100, "recalled")]),          # recalled stock does not count: low
            (10, [(1, 5, 100, "active"), (2, 50, 100, "active")]),  # low in branch 1, fine overall
            (10, [(1, 0, 100, "active"), (1, 11, 30, "active")]),   # empty batch ignored, 11 > 10: not low
        ]
        for i, (min_stock, batches) in enumerate(specs):
            m = Medicine(name_en=f"LS{i:02d}", name_ar=f"ls{i}", barcode=f"LS{i:04d}", category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=min_stock)
            db.add(m)
            db.flush()
            for k, (br, qty, days, status) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number=f"LS{i}-{k}", expiry_date=t + timedelta(days=days),
                                     quantity=qty, initial_quantity=max(qty, 1), purchase_price=1, selling_price=2, status=status))
        db.commit()
        db.close()

    def expected(self, db, branch_id):
        meds = db.query(Medicine).filter(Medicine.barcode.like("LS%")).order_by(Medicine.name_en, Medicine.id).all()
        return [m.name_en for m in meds if serialize_medicine(m, branch_id)["is_low_stock"]]

    def test_matches_serializer_rule_overall_and_per_branch(self):
        db = SessionLocal()
        try:
            for branch_id in (None, 1, 2):
                items, total = medicines_service.list_medicines(db, _Admin(), search="LS", branch_id=branch_id, low_stock_only=True, limit=100)
                self.assertEqual([i["name_en"] for i in items], self.expected(db, branch_id), f"branch={branch_id}")
                self.assertEqual(total, len(items))
                self.assertTrue(all(i["is_low_stock"] for i in items))
        finally:
            db.close()

    def test_paging_and_total(self):
        db = SessionLocal()
        try:
            want = self.expected(db, None)
            self.assertGreater(len(want), 2)
            page, total = medicines_service.list_medicines(db, _Admin(), search="LS", low_stock_only=True, limit=2, offset=1)
            self.assertEqual(total, len(want))
            self.assertEqual([i["name_en"] for i in page], want[1:3])
        finally:
            db.close()

    def test_query_count_does_not_grow_with_catalogue(self):
        db = SessionLocal()
        n = [0]
        listener = lambda *a, **k: n.__setitem__(0, n[0] + 1)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            medicines_service.list_medicines(db, _Admin(), search="LS", low_stock_only=True, limit=2)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
            db.close()
        self.assertLessEqual(n[0], 6)


if __name__ == "__main__":
    unittest.main()
