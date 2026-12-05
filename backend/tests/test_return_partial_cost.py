"""What two strips off a box cost the books.

A line sold by the box carries the box cost on its sale item. When part of that box comes back as strips or
tablets, the return row's quantity is in strips or tablets, so multiplying it by the box cost books whole boxes:
two strips of a 5.00 box cost 3.33, not 10.00. The ledger's return line and the report's refund adjustment both
read the cost that way. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_partialcost_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cost.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics.reports_schemas import _Scope  # noqa: E402
from app.modules.analytics.reports_service import _refund_adjustments  # noqa: E402
from app.modules.finance.accounting import _return_effects  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

STRIPS = 3
STRIP_TABS = 10
BOX_COST = 5.0


class ReturnPartialCost(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _new_med(self, name, price, boxes):
        db = SessionLocal()
        try:
            med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=BOX_COST, selling_price=price,
                           min_stock=0, strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{name}-B", quantity=boxes,
                                 purchase_price=BOX_COST, selling_price=price,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            return med.id
        finally:
            db.close()

    def _sell_one_box(self, med_id):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _return(self, sale_id, line_id, qty, unit):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": line_id, "quantity": qty, "unit": unit}],
                                 "reason": "customer"})

    def _ledger_return_cost(self):
        lo = clock.now() - timedelta(days=1)
        hi = clock.now() + timedelta(days=1)
        db = SessionLocal()
        try:
            return sum((row["cost"] for row in _return_effects(db, lo, hi, None)), 0)
        finally:
            db.close()

    def _report_return_cost(self, med_id):
        lo = clock.now() - timedelta(days=1)
        hi = clock.now() + timedelta(days=1)
        db = SessionLocal()
        try:
            rows = [r for r in _refund_adjustments(db, _Scope(None, lo, hi)) if r["medicine_id"] == med_id]
            return sum((r["cost"] for r in rows), 0)
        finally:
            db.close()

    def test_the_report_costs_a_strip_return_as_part_of_its_box(self):
        med_id = self._new_med("PCOST-REPORT", 30, 10)
        sale = self._sell_one_box(med_id)
        r = self._return(sale["id"], sale["items"][0]["id"], 2, "strip")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(self._report_return_cost(med_id)), 3.33, places=2,
                               msg="the product movement report takes the same two thirds of the box off the cost")

    def test_two_strips_off_a_box_cost_two_thirds_of_the_box(self):
        med_id = self._new_med("PCOST-STRIP", 30, 10)
        sale = self._sell_one_box(med_id)
        before = self._ledger_return_cost()  # the suite shares one database: take this return's own share
        r = self._return(sale["id"], sale["items"][0]["id"], 2, "strip")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(self._ledger_return_cost() - before), 3.33, places=2,
                               msg="two of three strips of a 5.00 box cost 3.33, not two whole boxes")

    def test_ten_tablets_off_a_box_cost_one_third_of_the_box(self):
        med_id = self._new_med("PCOST-TABS", 30, 10)
        sale = self._sell_one_box(med_id)
        before = self._ledger_return_cost()
        r = self._return(sale["id"], sale["items"][0]["id"], 10, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(self._ledger_return_cost() - before), 1.67, places=2,
                               msg="one strip of ten tablets off a 5.00 box costs 1.67, not ten boxes")

    def test_a_whole_box_back_costs_the_whole_box(self):
        med_id = self._new_med("PCOST-BOX", 30, 10)
        sale = self._sell_one_box(med_id)
        before = self._ledger_return_cost()
        r = self._return(sale["id"], sale["items"][0]["id"], 1, "box")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(self._ledger_return_cost() - before), 5.00, places=2)
