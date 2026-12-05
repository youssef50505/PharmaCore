"""A return handed back in tablets comes off a box sale as tablets, not as boxes.

The till stores a return in the unit the customer handed back, so a line sold in boxes can carry a return row in
tablets. The product-movement report subtracted that number from the box count and costed it at the box price, which
both hides stock and invents profit: on a 3x10 medicine a 5-tablet return against a 6-box sale read as five boxes
coming back at 10.00 each.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_movement_units_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TABLETS_PER_BOX = 30  # 3 strips x 10 tablets


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ProductMovementReturnUnitTests(unittest.TestCase):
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
        cls.admin = login(cls.c, "admin", "admin123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # a medicine of its own per test: the report sums a whole window, so one test's sale must not feed another
        self.med_id = self._medicine(f"Three Ten {id(self)}")

    def _medicine(self, barcode):
        db = SessionLocal()
        try:
            med = Medicine(name_en="Three Ten", name_ar="تلاتة عشرة", barcode=barcode, purchase_price=10.0,
                           selling_price=30.0, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{barcode}-L1", quantity=10,
                                 purchase_price=10.0, selling_price=30.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            return med.id
        finally:
            db.close()

    def sell_and_return_tablets(self, boxes, tablets):
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": boxes * 30.0,
            "items": [{"medicine_id": self.med_id, "quantity": boxes}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        sale = sale.json()
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": tablets, "unit": "tablet"}],
            "reason": "handed back part of a box"})
        self.assertEqual(ret.status_code, 200, ret.text)
        return sale, ret.json()

    def row(self):
        r = self.c.get("/api/reports/product-movement", headers=self.admin, params={"days": 30, "limit": 50})
        self.assertEqual(r.status_code, 200, r.text)
        return next((x for x in r.json()["top"] if x["medicine_id"] == self.med_id), None)

    def test_a_tablet_return_against_a_box_sale_costs_and_counts_as_tablets(self):
        self.sell_and_return_tablets(6, 5)
        row = self.row()
        self.assertIsNotNone(row, "the medicine sold six boxes, it belongs in best sellers")
        # 6 boxes = 180.00, less the 5.00 refunded
        self.assertEqual(row["revenue"], 175.0, row)
        # cost 60.00 less 5 tablets' share of a 10.00 box (1.67)
        self.assertEqual(row["profit"], 116.67, row)
        # 175 tablets left: 5 boxes and 25 tablets, however the report splits the two columns
        self.assertEqual(row["boxes_sold"] * TABLETS_PER_BOX + row["loose_units_sold"], 175, row)

    def test_a_medicine_whose_box_came_back_as_tablets_is_still_in_the_ranking(self):
        self.sell_and_return_tablets(1, 5)
        row = self.row()
        self.assertIsNotNone(row, "25 tablets of a box sold this month must still be listed")
        self.assertEqual(row["boxes_sold"] * TABLETS_PER_BOX + row["loose_units_sold"], 25, row)


if __name__ == "__main__":
    unittest.main()
