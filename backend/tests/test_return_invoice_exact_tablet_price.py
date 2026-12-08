"""A return invoice line that carries no price is priced by the server, exactly.

The screen used to fill the price field with the tablet price rounded to the piaster (25.00 / 30 = 0.83) and send
it, and the 0.01 guard let it through: 30 tablets refunded 24.90 while the same stock as one box refunded 25.00.
The screen no longer sends a price it did not get from a person, so this pins the server side of that: a line with
no unit_price is worth the medicine's own selling price, to the piaster, in either unit."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retprice_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnInvoiceExactTabletPriceTests(unittest.TestCase):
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
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            # No sale behind it: this file pins the price of a line that carries none, and a branch that has sold
            # the medicine prices the return off that sale first (#2089), so the seed's demo sales have to go.
            db.query(SaleReturnItem).delete()
            db.query(SaleReturn).delete()
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            med.selling_price = 25.0
            med.strips_per_box = 3
            med.tablets_per_strip = 10
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)
        # The branch's own sale at the price this file reads: an invoice-less return is priced off the sale lines it
        # consumes (#2089), so the box it gives back has to be a box this branch sold at 25.00.
        sold = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(200, sold.status_code, sold.text)

    def give_back(self, unit, qty, price=None):
        line = {"medicine_id": self.med_id, "quantity": qty, "unit": unit,
                "batch_number": "B-EXACT", "expiry_date": "2028-06-30",
                # the lot is incidental setup here (this file tests the refund price, not the batch rule):
                # opening it by name is deliberate, never the default (#2448)
                "create_missing_batch": True}
        if price is not None:
            line["unit_price"] = price
        r = self.c.post("/api/returns", headers=self.h,
                        json={"branch_id": 1, "refund_method": "cash", "items": [line], "reason": "brought back"})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_thirty_tablets_without_a_price_refund_the_whole_box(self):
        ret = self.give_back("tablet", 30)
        self.assertAlmostEqual(25.0, float(ret["refund_amount"]), places=2,
                               msg="a tablet line priced by the server must not lose the fraction of a piaster")

    def test_one_box_without_a_price_refunds_the_same_money(self):
        ret = self.give_back("box", 1)
        self.assertAlmostEqual(25.0, float(ret["refund_amount"]), places=2)

    def test_a_price_the_pharmacist_sets_is_what_is_refunded(self):
        ret = self.give_back("tablet", 30, price=0.83)  # the rounded guess the screen used to send
        self.assertAlmostEqual(24.9, float(ret["refund_amount"]), places=2,
                               msg="a price a person typed is still the price, even when it is the old guess")


if __name__ == "__main__":
    unittest.main()
