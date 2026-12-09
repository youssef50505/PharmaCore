"""A box off an expired lot comes back to the lot it came from, not to a healthy one (#2054).

Measured on main before this change, as a pharmacist: a return that named the expired lot was refused with
`400 batch_expired`, and the same return with the lot number dropped went through with 200 and put the box on a lot
that expires in 2028 - where the till would sell it as new. The refusal is what produced the lie: the pharmacist
holding an expired box has to record it somehow, and the only accepted way was the wrong one.

Accepting the truth does not put the box back on sale: the lot's own expiry keeps the till away from it, and the last
test here pins that. Isolated temporary SQLite database.
"""
import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expiredreturn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expiredreturn.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturnItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpiredReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="EXPIRY MED", name_ar="دواء", barcode="P2054", purchase_price=40.0,
                           selling_price=100.0, official_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            self.med_id = med.id
            today = clock.today()
            # only the lot that will expire, so the sale below takes it and nothing else
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="EXP-1",
                                 expiry_date=today + dt.timedelta(days=5), quantity=2, initial_quantity=2,
                                 purchase_price=40.0, selling_price=100.0, status="active"))
            db.commit()
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"),
                                        "pharmacist": ("pharmacist", "pharma123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, opened.status_code, opened.text)

    # -- helpers ---------------------------------------------------------------------------------------------
    def _sell(self, quantity=2):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box"}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _add_healthy_lot(self):
        """The shelf the lie landed on: a lot that expires in 2028, added after the sale so the sale cannot pick it."""
        db = SessionLocal()
        try:
            db.add(MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number="OK-1",
                                 expiry_date=clock.today() + dt.timedelta(days=400), quantity=2, initial_quantity=2,
                                 purchase_price=40.0, selling_price=100.0, status="active"))
            db.commit()
        finally:
            db.close()

    def _expire_the_sold_lot(self):
        """The box went out while the lot was good, and the lot expires while it is with the customer."""
        db = SessionLocal()
        try:
            lot = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "EXP-1").one()
            lot.expiry_date = clock.today() - dt.timedelta(days=1)
            db.commit()
            return lot.id
        finally:
            db.close()

    def _lots(self):
        db = SessionLocal()
        try:
            return {b.batch_number: b.quantity for b in
                    db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id).all()}
        finally:
            db.close()

    def _returned_lots(self):
        db = SessionLocal()
        try:
            return [item.batch_id for item in db.query(SaleReturnItem).all()]
        finally:
            db.close()

    def _return(self, payload):
        return self.c.post("/api/returns", headers=self.h["admin"],
                           json={"branch_id": 1, "refund_method": "cash", "items": [payload]})

    # -- tests -----------------------------------------------------------------------------------------------
    def test_a_return_that_names_the_expired_lot_is_accepted_and_written_to_it(self):
        self._sell(2)
        self._add_healthy_lot()
        expired_lot = self._expire_the_sold_lot()
        self.assertEqual({"EXP-1": 0, "OK-1": 2}, self._lots())

        r = self._return({"medicine_id": self.med_id, "quantity": 1, "unit": "box", "batch_id": expired_lot})
        self.assertEqual(200, r.status_code, f"the lot the box came from is the truth, not a refusal: {r.text}")
        self.assertEqual({"EXP-1": 1, "OK-1": 2}, self._lots(),
                         "the box goes back on the expired lot and the healthy lot does not grow")
        self.assertEqual([expired_lot], self._returned_lots())

    def test_a_return_that_names_no_lot_takes_the_lot_the_sale_came_from(self):
        """This is the lie: before, the unnamed return took the lot with the latest expiry and the box became new stock."""
        self._sell(2)
        self._add_healthy_lot()
        expired_lot = self._expire_the_sold_lot()

        r = self._return({"medicine_id": self.med_id, "quantity": 1, "unit": "box"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual({"EXP-1": 1, "OK-1": 2}, self._lots(),
                         "an unnamed return must not put an expired box on a lot that is still good")
        self.assertEqual([expired_lot], self._returned_lots())

    def test_the_returned_box_is_not_sellable_afterwards(self):
        self._sell(2)
        self._add_healthy_lot()
        expired_lot = self._expire_the_sold_lot()
        self.assertEqual(200, self._return({"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                                            "batch_id": expired_lot}).status_code)
        self.assertEqual({"EXP-1": 1, "OK-1": 2}, self._lots())

        sale = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 3, "unit": "box"}]})
        self.assertEqual(400, sale.status_code, f"the expired lot must stay unsellable: {sale.text}")
        self.assertEqual("batch_expired", sale.json().get("code"), sale.text)


if __name__ == "__main__":
    unittest.main()
