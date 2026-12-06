"""#1350, the dashboard card: its low_stock_count must answer the same question as the bell and the catalogue list.

A medicine with no batch rows at all is not low stock (#188). The dashboard counted it, so after a catalogue import
the card read as "the whole catalogue is below its minimum" while the bell stayed silent and the list showed nothing.
An emptied medicine still counts: batch rows are never hard-deleted.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashnever_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics.dashboard_service import _stock_kpis  # noqa: E402


class DashboardNeverStockedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add(Branch(name_en="A", name_ar="أ", code="DA"))
        db.flush()
        t = clock.today()

        def med(name, min_stock=5):
            m = Medicine(name_en=name, name_ar=name, barcode=name, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=20, min_stock=min_stock, strips_per_box=1, tablets_per_strip=10)
            db.add(m)
            db.flush()
            return m

        med("NEVER")  # imported catalogue item, never purchased: no batch rows at all
        emptied = med("EMPTIED")
        db.add(MedicineBatch(medicine_id=emptied.id, branch_id=1, batch_number="E-1", expiry_date=t + timedelta(days=200),
                             quantity=0, loose_units=0, initial_quantity=5, purchase_price=10, selling_price=20, status="active"))
        plenty = med("PLENTY")
        db.add(MedicineBatch(medicine_id=plenty.id, branch_id=1, batch_number="P-1", expiry_date=t + timedelta(days=200),
                             quantity=50, initial_quantity=50, purchase_price=10, selling_price=20, status="active"))
        db.commit()
        db.close()

    def test_the_card_does_not_count_a_never_stocked_medicine(self):
        db = SessionLocal()
        try:
            kpis, alerts, _expiring = _stock_kpis(db, None, clock.today())
        finally:
            db.close()
        # only EMPTIED is low: NEVER has no batch row, PLENTY has stock
        self.assertEqual(kpis["low_stock_count"], 1, kpis)
        self.assertEqual([a.get("name_en") for a in alerts], ["EMPTIED"], alerts)


if __name__ == "__main__":
    unittest.main()
