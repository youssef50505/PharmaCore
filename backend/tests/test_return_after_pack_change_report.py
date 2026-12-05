"""Reports and the ledger: a pack correction after the sale must not reprice an old return.

#1162 gave a sale line its own pack snapshot, so the refund a customer gets is a share of the tablets the line
stands for, not of the pack the pharmacy stocks today. The two readers of that return were left behind: the
ledger's cost of the return and the per-medicine report's units still divide by the medicine as it is now.

Scenario: a box of two strips of ten (20 tablets) at 40.00, three boxes sold, then the pack is corrected to four
strips of five. The customer hands back one strip - ten tablets, half of the box he bought. The refund is right
(half the box, 20.00), but the ledger charges the return a quarter of the box and the report takes five tablets
off the units sold instead of ten. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packreport_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packreport.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BOX_PRICE = 40
BOX_COST = 10


class PackChangeAfterTheSale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        db = SessionLocal()
        try:
            med = Medicine(name_en="PACKREP", name_ar="PACKREP", barcode="PACKREP", purchase_price=BOX_COST,
                           selling_price=BOX_PRICE, min_stock=0, strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PACKREP-B", quantity=40,
                                 purchase_price=BOX_COST, selling_price=BOX_PRICE,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _repackage(self, strips, tabs_per_strip):
        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            med.strips_per_box = strips
            med.tablets_per_strip = tabs_per_strip
            db.commit()
        finally:
            db.close()

    def _report(self, day):
        r = self.c.get(f"/api/reports/sales-by-medicine?date_from={day}&date_to={day}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = [x for x in r.json()["rows"] if x["medicine_id"] == self.med_id]
        self.assertEqual(len(rows), 1, r.text)
        return rows[0]

    def test_the_report_and_the_ledger_still_use_the_pack_the_line_was_sold_under(self):
        today = clock.today().isoformat()
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 3}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id, line = sale.json()["id"], sale.json()["items"][0]
        self.assertEqual(self._report(today)["units_sold"], 60)  # three boxes of twenty, in tablets

        self._repackage(4, 5)  # the pharmacy now stocks four strips of five in a box

        ret = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "strip"}], "reason": "customer"})
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertEqual(float(ret.json()["refund_amount"]), 20.00, "half the box he bought")

        row = self._report(today)
        # one strip of the pack he bought is ten tablets, not the five the new pack calls a strip
        self.assertEqual(row["units_sold"], 50, "60 tablets less the ten in the strip he handed back")
        # revenue 120 - 20, cost 30 - half a box (5.00): profit 75.00. A quarter of a box would read 72.50
        self.assertEqual(Decimal(str(row["revenue"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(row["profit"])), Decimal("75.00"))


if __name__ == "__main__":
    unittest.main()
