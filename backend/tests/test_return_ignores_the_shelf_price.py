"""A return pays what was paid, not what the shelf says now.

The catalogue price can move between the sale and the return - a supplier increase, a repricing, a promotion ending -
and the customer is still owed the money they handed over. This walks that case and pins the refund to the sale line's
own price plus its own VAT share: three boxes at 33.33 sold at 14%, the price then moved to 50.00, one box back pays
38.00, never the 57.00 the shelf would give today (#2158).
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shelf_price_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 's.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleReturnItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReturnPaysWhatWasPaidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine)
                   .filter(Medicine.requires_prescription == False,  # noqa: E712
                           Medicine.controlled_class == "",
                           Medicine.is_active == True)  # noqa: E712
                   .first())
            cls.med_id = med.id
            med.selling_price = 33.33
            # the seed marks medicine exempt; this bill is about which price the refund reads, so it carries VAT
            med.tax_treatment = "shop"
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_one_box_back_after_a_price_rise_pays_the_sold_price(self):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 200.0, "tax_rate": 14,
            "items": [{"medicine_id": self.med_id, "quantity": 3}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(money(sale["items"][0]["line_total"]), Decimal("99.99"), sale["items"][0])

        # the shelf moves after the customer has paid: 33.33 -> 50.00
        db = SessionLocal()
        try:
            db.get(Medicine, self.med_id).selling_price = 50.00
            db.commit()
        finally:
            db.close()

        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "price moved"})
        self.assertEqual(ret.status_code, 200, ret.text)
        body = ret.json()
        # 33.33 plus its own 14% share: 37.9962, the money the customer handed over for that box
        self.assertEqual(money(body["refund_amount"]), Decimal("38.00"), body)
        self.assertNotEqual(money(body["refund_amount"]), Decimal("57.00"), body)  # what 50.00 + 14% would pay
        db = SessionLocal()
        try:
            stored = db.query(SaleReturnItem).filter(SaleReturnItem.sale_item_id == sale["items"][0]["id"]).first()
            self.assertIsNotNone(stored)
            self.assertEqual(money(stored.unit_price), Decimal("38.00"), stored.unit_price)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
