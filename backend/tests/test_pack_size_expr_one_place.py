"""The pack-size expression lives in one place, and the numbers it feeds do not move.

Five surfaces built the same CASE for the tablets in a box (the stock valuation, the dashboard KPIs, the owner's
low-stock count, the low-stock export sheet and the stock-on-hand report). They all call tablets_per_box_expr() now.
This pins the numbers each of those surfaces returns for one fixture, including the two pack shapes the CASE has to
get right: a real pack, and a medicine whose pack columns are 0 or 1, where the expression must still say 1 and never 0
(a division by zero would break the report, and a pack of 0 would value loose tablets at infinity).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics.dashboard_service import _stock_kpis  # noqa: E402
from app.modules.analytics.owner_kpi_service import _low_stock_count  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _low_stock_sheet  # noqa: E402
from app.modules.analytics.report_extras_service import _stock_on_hand  # noqa: E402
from app.modules.inventory.stock_service import valuation_summary  # noqa: E402


class _Owner:
    role = "admin"
    id = 1
    branch_id = None
    permissions = {}


class PackSizeOnePlaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add_all([Branch(name_en="A", name_ar="أ", code="PA"), Branch(name_en="B", name_ar="ب", code="PB")])
        db.flush()
        t = clock.today()
        specs = [  # (name, strips, tablets_per_strip, min_stock, buy, sell, [(qty, loose)])
            ("PK20", 2, 10, 2, 100, 150, [(2, 15)]),   # pack 20: 2 boxes + 15 loose = 2.75 box equivalents, 55 tablets
            ("PK01", 1, 1, 4, 10, 20, [(5, 0)]),       # pack 1 through the else_=1 branch: 5 tablets
            ("PK00", 0, 0, 2, 7, 10, [(0, 1)]),        # pack 0/0 is still 1, never a division by zero: 1 tablet
            ("PK99", 10, 10, 1, 3, 5, []),             # pack 100, no batches at all: 0 tablets
        ]
        for name, strips, per_strip, min_stock, buy, sell, batches in specs:
            m = Medicine(name_en=name, name_ar=name, barcode=name, category="x", dosage_form="Tablet",
                         purchase_price=buy, selling_price=sell, min_stock=min_stock,
                         strips_per_box=strips, tablets_per_strip=per_strip)
            db.add(m)
            db.flush()
            for k, (qty, loose) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"{name}-{k}",
                                     expiry_date=t + timedelta(days=200), quantity=qty, loose_units=loose,
                                     initial_quantity=max(qty, 1), purchase_price=buy, selling_price=sell,
                                     status="active"))
        db.commit()
        db.close()

    def test_the_valuation_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            v = valuation_summary(db, None, clock.today(), _Owner())
        finally:
            db.close()
        # 2 + 5 + 0 boxes plus 15/20 + 0 + 1/1 of an opened box (7.75), floored to whole box equivalents
        self.assertEqual(v["total_active_units"], 8, v)
        self.assertEqual(v["total_batches"], 3, v)
        self.assertEqual(v["cost_value"], 332.0, v)     # (2 + 0.75) * 100 + 5 * 10 + 1 * 7
        self.assertEqual(v["retail_value"], 522.5, v)   # 2.75 * 150 + 5 * 20 + 1 * 10

    def test_the_dashboard_card_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            kpis, _alerts, _expiring = _stock_kpis(db, None, clock.today())
        finally:
            db.close()
        # whole boxes plus the share of an opened box, floored: 7 + 1.75 -> 8
        self.assertEqual(kpis["total_stock_units"], 8, kpis)
        # PK00 (1 tablet of a minimum 2) and PK99 (no stock at all, minimum 1)
        self.assertEqual(kpis["low_stock_count"], 2, kpis)

    def test_the_owner_digest_counts_the_same_low_stock(self):
        db = SessionLocal()
        try:
            count = _low_stock_count(db, None, clock.today())
        finally:
            db.close()
        # the digest reads stock through the batches, so a medicine with no batch at all is not in its count
        self.assertEqual(count, 1)

    def test_the_low_stock_export_sheet_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            sheet = _low_stock_sheet(ExportRequest(db=db, user=_Owner(), ar=False, branch_id=None,
                                                   month=None, date_from=None, date_to=None))
        finally:
            db.close()
        rows = [[r[1], r[3], r[4]] for r in sheet.rows]
        # whole box-equivalents in the column: 1 tablet of a pack of 1 is 1, and a pack of 100 with no stock is 0
        self.assertEqual(rows, [["PK00", "1", "2"], ["PK99", "0", "1"]], sheet.rows)

    def test_the_stock_on_hand_report_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            stock = _stock_on_hand(db, None)
        finally:
            db.close()
        by_name = {}
        for mid, (units, value) in stock.items():
            by_name[db.get(Medicine, mid).name_en] = (units, float(value))
        self.assertEqual(by_name, {"PK20": (2, 275.0), "PK01": (5, 50.0), "PK00": (1, 7.0)}, by_name)


if __name__ == "__main__":
    unittest.main()
