"""The reconciliation's unapplied supplier credit is the same figure as the per-supplier sum, read in one query."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_credtotal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Supplier, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing.supplier_credit import unapplied_credit, unapplied_credit_total  # noqa: E402


class UnappliedCreditTotalTests(unittest.TestCase):
    def test_total_equals_sum_of_per_supplier(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            sups = db.query(Supplier).order_by(Supplier.id).limit(3).all()
            cols = {c.name for c in SupplierCreditNote.__table__.columns}
            for i, (sup, amt, applied) in enumerate([(sups[0], 50.5, 10.25), (sups[0], 20, 20), (sups[1], 7.13, 0), (sups[2], 5, 9)]):
                kw = dict(supplier_id=sup.id, amount=amt, applied_amount=applied)
                if "credit_number" in cols:
                    kw["credit_number"] = f"CN-T{i}"
                if "reason" in cols:
                    kw["reason"] = "t"
                db.add(SupplierCreditNote(**kw))
            db.commit()
            expected = sum((unapplied_credit(db, s.id) for s in db.query(Supplier).all()), unapplied_credit(db, -1))
            self.assertEqual(unapplied_credit_total(db), expected)
            self.assertGreater(expected, 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
