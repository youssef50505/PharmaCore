"""The low_stock export sheet decides available quantity in SQL; it must give exactly the rows the
old Python pass gave (sellable quantity <= min_stock: active, unexpired batches with units; expired,
recalled/returned and empty batches do not count; branch filter applies; a medicine with no sellable
stock counts as 0, so min_stock = 0 still lists it), for both the owner and the trimmed staff sheet."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lowx_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lowx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _low_stock_sheet  # noqa: E402


class _User:
    def __init__(self, role):
        self.role = role
        self.id = 1
        self.branch_id = None
        self.permissions = {}


OWNER = _User("admin")          # is_owner -> sees the purchase price column
PHARMACIST = _User("pharmacist")  # trimmed sheet (no Purchase Price)


class LowStockExportSqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add_all([Branch(name_en="A", name_ar="أ", code="LA"), Branch(name_en="B", name_ar="ب", code="LB")])
        db.flush()
        t = clock.today()
        specs = [  # (min_stock, [(branch, qty, days_to_expiry, status)])
            (10, []),                                                    # no batches: available 0 <= 10
            (10, [(1, 50, 100, "active")]),                              # plenty: out
            (10, [(1, 10, 100, "active")]),                              # exactly min: in
            (10, [(1, 50, -5, "active"), (1, 50, 100, "recalled"), (1, 20, 100, "returned")]),  # none sellable: in
            (0, [(1, 0, 100, "active")]),                                # empty batch, min 0: 0 <= 0 in
            (4, [(1, 2, 100, "active"), (2, 5, 100, "active")]),         # branch 1 low (2), overall fine (7)
            (3, [(2, 1, 100, "active")]),                                # low in branch 2; branch 1 has 0 <= 3
        ]
        for i, (min_stock, batches) in enumerate(specs):
            m = Medicine(name_en=f"LX{i:02d}", name_ar=f"lx{i}", barcode=f"LX{i:04d}", category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=min_stock)
            if i == 1:
                m.is_active = False  # inactive medicine never exports, even with plenty of stock
            db.add(m)
            db.flush()
            for k, (br, qty, days, status) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number=f"LX{i}-{k}", expiry_date=t + timedelta(days=days),
                                     quantity=qty, initial_quantity=max(qty, 1), purchase_price=1, selling_price=2, status=status))
        db.commit()
        db.close()

    def reference_rows(self, db, branch_id):
        """The old Python pass, verbatim, over the same dataset."""
        out = []
        meds = db.query(Medicine).filter(Medicine.is_active == True, Medicine.barcode.like("LX%")).all()  # noqa: E712
        t = clock.today()
        for m in meds:
            available = sum(
                b.quantity for b in m.batches
                if (not branch_id or b.branch_id == branch_id) and b.status == "active" and b.quantity > 0 and b.expiry_date > t
            )
            if available <= m.min_stock:
                out.append((m.name_en, str(available), str(m.min_stock)))
        return sorted(out)

    def sheet(self, db, user, branch_id):
        req = ExportRequest(db=db, user=user, ar=False, branch_id=branch_id, month=None, date_from=None, date_to=None)
        return _low_stock_sheet(req)

    def test_matches_python_pass_overall_and_per_branch(self):
        db = SessionLocal()
        try:
            for branch_id in (None, 1, 2):
                s = self.sheet(db, OWNER, branch_id)
                got = sorted((r[1], r[3], r[4]) for r in s.rows)
                self.assertEqual(got, self.reference_rows(db, branch_id), f"branch={branch_id}")
                self.assertTrue(all(r[1].startswith("LX") for r in s.rows))
        finally:
            db.close()

    def test_owner_gets_price_column_staff_does_not(self):
        db = SessionLocal()
        try:
            owner_sheet = self.sheet(db, OWNER, None)
            self.assertIn("Purchase Price", owner_sheet.headers)
            self.assertEqual(len(owner_sheet.headers), 6)
            staff_sheet = self.sheet(db, PHARMACIST, None)
            self.assertNotIn("Purchase Price", staff_sheet.headers)
            self.assertEqual(len(staff_sheet.headers), 5)
            self.assertEqual([r[:5] for r in owner_sheet.rows], staff_sheet.rows)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
