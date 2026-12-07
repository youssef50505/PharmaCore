"""The low-stock notification says what the rule counted, the way the page says it.

The rule decides low stock in whole tablets, so a lot left as loose tablets is low - and the message used to floor the
count to whole boxes and print "(0)", which reads as out of stock on the one surface that reaches a phone. The count is
now printed as the page prints it: whole boxes, then the loose tablets of an opened box, and "5 tablets" when nothing
whole is left. These tests read the notification text itself, not the model fields behind it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alertunit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'au.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Notification  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402


class LowStockAlertUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def test_the_message_says_tablets_when_only_loose_tablets_are_left(self):
        db = SessionLocal()
        try:
            db.query(Notification).delete()
            db.query(MedicineBatch).delete()
            db.query(Medicine).delete()
            branch = Branch(name_en="B", name_ar="ف", code="B1")
            db.add(branch)
            db.flush()
            t = clock.today()
            specs = [  # (name_en, name_ar, barcode, quantity, loose_units)
                ("LOOSEONLY", "مفرود", "AU1", 0, 5),   # 5 tablets, not one whole box: was printed as (0)
                ("MIXED", "مختلط", "AU2", 2, 5),       # 2 boxes and 5 loose tablets: 45 tablets
                ("WHOLE", "كامل", "AU3", 4, 0),        # 4 whole boxes: 80 tablets
            ]
            for name_en, name_ar, barcode, quantity, loose in specs:
                med = Medicine(name_en=name_en, name_ar=name_ar, barcode=barcode, purchase_price=1, selling_price=2,
                               min_stock=10, strips_per_box=10, tablets_per_strip=2)  # 20 a box
                db.add(med)
                db.flush()
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number=f"{barcode}-1",
                                     expiry_date=t + timedelta(days=300), quantity=quantity, loose_units=loose,
                                     initial_quantity=max(quantity, 1), purchase_price=1, selling_price=2,
                                     status="active"))
            db.commit()
            scan_alerts(db)
            note = db.query(Notification).filter(Notification.category == "low_stock").one()
            self.assertEqual(
                note.message_en,
                "3 medicines at or below minimum stock: LOOSEONLY (5 tablets), MIXED (2 boxes, 5 tablets), "
                "WHOLE (4 boxes).",
                note.message_en,
            )
            self.assertEqual(
                note.message_ar,
                # the count leads in parentheses now: "3 صنف وصل" agreed in neither the noun nor the verb (#1716)
                "أصناف وصلت للحد الأدنى أو أقل (3): مفرود (5 أقراص)، مختلط (2 علبتين و5 أقراص)، كامل (4 علب).",
                note.message_ar,
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
