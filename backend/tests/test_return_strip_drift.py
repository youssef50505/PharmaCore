"""A whole box that comes back one strip at a time.

A box of 3 strips cannot be split into thirds exactly, so counting what came back as a fraction of the line
(1/3 + 1/3 + 1/3) leaves it a hair short of the line and the invoice never counts as fully returned. The same
return made in one call (3 strips) or as 2 + 1 does land on the line. Counting in tablets keeps it exact.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stripdrift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drift.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

STRIPS = 3        # strips per box: one third does not terminate in decimal
STRIP_TABS = 10


class ReturnStripDrift(unittest.TestCase):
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
            med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=5, selling_price=price,
                           min_stock=0, strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{name}-B", quantity=boxes,
                                  purchase_price=5, selling_price=price,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.commit()
            return med.id, batch.id
        finally:
            db.close()

    def _sell(self, med_id):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _return(self, sale_id, line_id, strips):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": line_id, "quantity": strips, "unit": "strip"}],
                                 "reason": "customer"})

    def _sale(self, sale_id):
        db = SessionLocal()
        try:
            s = db.get(Sale, sale_id)
            db.refresh(s)
            return s.status
        finally:
            db.close()

    def test_a_box_back_in_one_call_is_fully_returned(self):
        med_id, _b = self._new_med("DRIFT-ONE", 30, 10)
        sale = self._sell(med_id)
        r = self._return(sale["id"], sale["items"][0]["id"], 3)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._sale(sale["id"]), "refunded")

    def _roll_shift(self):
        """Close the open drawer and open the next one: the returns before and after are in different sessions."""
        db = SessionLocal()
        try:
            sh = (db.query(Shift).filter(Shift.branch_id == 1, Shift.status == "open")
                  .order_by(Shift.id.desc()).first())
            shift_id = sh.id
        finally:
            db.close()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h,
                        json={"counted_cash": 0, "difference_reason": "test roll"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_box_back_strip_by_strip_is_fully_returned_too(self):
        med_id, _b = self._new_med("DRIFT-THREE", 30, 10)
        sale = self._sell(med_id)
        line_id = sale["items"][0]["id"]
        for _ in range(STRIPS):
            r = self._return(sale["id"], line_id, 1)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._sale(sale["id"]), "refunded",
                         "every strip of the box came back, so the invoice is fully returned")

    def test_the_same_split_across_a_shift_boundary_is_fully_returned(self):
        """The verdict cannot depend on one drawer session: a strip before the close, two after."""
        med_id, _b = self._new_med("DRIFT-SHIFT", 30, 10)
        sale = self._sell(med_id)
        line_id = sale["items"][0]["id"]
        r = self._return(sale["id"], line_id, 1)
        self.assertEqual(r.status_code, 200, r.text)
        self._roll_shift()
        for _ in range(STRIPS - 1):
            r = self._return(sale["id"], line_id, 1)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._sale(sale["id"]), "refunded",
                         "the box came back across two drawers, so the invoice is still fully returned")
