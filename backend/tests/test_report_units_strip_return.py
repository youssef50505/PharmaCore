"""Reports: a strip handed back takes a strip off the units sold, not one tablet.

The per-medicine sales report (and the analytics leaders behind it) counts a medicine in its smallest unit: boxes
are converted with tablets per box, and every non-box return is subtracted from the loose quantity as if its
quantity were already in tablets. A return is stored in its own unit, so one strip comes back as quantity 1 and
takes a single tablet off the count - nine tablets of an under-count for a strip of ten, ten times the strip's
worth on a bigger box. The customer handed back a whole strip; the report must say so. Isolated temporary SQLite
database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_unitsstrip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'unitsstrip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SPB, TPS = 2, 10  # two strips of ten tablets: 20 tablets in a box


class ReportUnitsStripReturn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="STRIP-UNITS", name_ar="STRIP-UNITS", barcode="STRIP-UNITS",
                           purchase_price=10, selling_price=40, min_stock=0,
                           strips_per_box=SPB, tablets_per_strip=TPS)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SU-1", quantity=20,
                                 purchase_price=10, selling_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _row(self, day):
        r = self.c.get(f"/api/reports/sales-by-medicine?date_from={day}&date_to={day}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = [x for x in r.json()["rows"] if x["medicine_id"] == self.med_id]
        self.assertEqual(len(rows), 1, r.text)
        return rows[0]

    def test_a_strip_returned_off_a_box_line_comes_off_in_tablets(self):
        today = clock.today().isoformat()
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 3}],
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id, item_id = sale.json()["id"], sale.json()["items"][0]["id"]
        before = self._row(today)
        self.assertEqual(before["units_sold"], 60)  # three boxes of twenty, in tablets

        ret = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": 1, "unit": "strip"}], "reason": "customer"})
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertEqual(float(ret.json()["refund_amount"]), 20.00)  # a strip is half a box of 40

        after = self._row(today)
        self.assertEqual(after["unit"], "tablet")
        self.assertEqual(after["units_sold"], 50,
                         "one strip of ten tablets came back: 60 - 10, not 60 - 1")

    def test_the_money_is_right_so_only_the_units_are_wrong(self):
        today = clock.today().isoformat()
        row = self._row(today)
        # 3 boxes at 40 = 120, less the strip's 20 = 100: revenue and profit net the refund correctly, the unit
        # count does not, so a fix must move the units only
        self.assertEqual(round(row["revenue"], 2), 100.00)
        self.assertEqual(row["units_sold"], 50)

if __name__ == "__main__":
    unittest.main()
