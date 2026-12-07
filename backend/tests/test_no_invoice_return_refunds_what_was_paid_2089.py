"""#2089: a return without an invoice pays back what the customer paid, not the catalog price.

A customer brings back goods with no invoice. The till may only give back money that was actually taken for
those goods: the net price after the line discount and the invoice discount. Refunding the catalog price either
overpays the customer (when other, dearer units hide the gap in the allowance) or refuses the return outright
(the catalog price is above what is left to refund), and both are the same defect.

Every case sells through the POS API and returns through the returns API; the money is read back from the
response and from the return's own rows, so moving the total without moving the rows still fails here.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="ret2089_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ret2089.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturnItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


def money(value):
    return round(float(value), 2)


class NoInvoiceReturnRefundsWhatWasPaid(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        seed_database(db)
        db.query(ShiftMember).delete()
        db.query(Shift).delete()
        self.meds = {}
        for tag, price in (("telfast", "148.00"), ("betadine", "76.00")):
            med = Medicine(name_en=tag.title(), name_ar=tag, barcode=f"BAR-{tag}-2089",
                           purchase_price=float(price) / 2, selling_price=float(price),
                           strips_per_box=2, tablets_per_strip=5, requires_prescription=False,
                           controlled_class="", is_active=True)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{tag}",
                                 expiry_date=date.today() + timedelta(days=400), quantity=40,
                                 loose_units=0, initial_quantity=40, purchase_price=float(price) / 2,
                                 selling_price=float(price), status="active"))
            self.meds[tag] = med.id
        db.commit()
        db.close()
        self.client = TestClient(app)
        self.headers = login_headers(self.client, {"admin": ("admin", "admin123")})["admin"]
        opened = self.client.post("/api/shifts/open", headers=self.headers,
                                  json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(opened.status_code, 200, opened.text)

    def sell(self, tag, quantity=1, unit=None, discount=None):
        item = {"medicine_id": self.meds[tag], "quantity": quantity}
        if unit:
            item["unit"] = unit
        if discount:
            item["discount_amount"] = discount
        sold = self.client.post("/api/sales", headers=self.headers, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 5000, "items": [item]})
        self.assertIn(sold.status_code, (200, 201), sold.text)
        return sold.json()

    def give_back(self, tag, quantity=1, unit=None):
        line = {"medicine_id": self.meds[tag], "quantity": quantity, "unit": unit or "box"}
        return self.client.post("/api/returns", headers=self.headers, json={
            "branch_id": 1, "refund_method": "cash", "items": [line]})

    def return_rows(self, return_id):
        db = SessionLocal()
        try:
            rows = db.query(SaleReturnItem).filter(SaleReturnItem.return_id == return_id).all()
            return [(r.sale_item_id, r.unit, r.quantity, money(r.amount)) for r in rows]
        finally:
            db.close()

    def test_a_discounted_box_comes_back_at_the_price_that_was_paid(self):
        """The only box sold went out at 68.40. The till owes 68.40 back, not a refusal."""
        sold = self.sell("betadine", discount="7.60")
        self.assertEqual(money(sold["total_amount"]), 68.40)

        answer = self.give_back("betadine")

        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(money(answer.json()["refund_amount"]), 68.40)

    def test_a_discounted_box_sold_alone_is_not_refunded_at_the_catalog_price(self):
        """133.20 was paid; 148.00 back would be 14.80 out of the drawer for one box."""
        sold = self.sell("telfast", discount="14.80")
        self.assertEqual(money(sold["total_amount"]), 133.20)

        answer = self.give_back("telfast")

        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(money(answer.json()["refund_amount"]), 133.20)

    def test_two_boxes_at_different_prices_come_back_on_their_own_sale_lines(self):
        """One request for two boxes, sold at 148.00 and 133.20: the rows carry each box's own money."""
        first = self.sell("telfast")
        second = self.sell("telfast", discount="14.80")
        self.assertEqual(money(first["total_amount"]), 148.00)
        self.assertEqual(money(second["total_amount"]), 133.20)

        answer = self.give_back("telfast", quantity=2)

        self.assertEqual(answer.status_code, 200, answer.text)
        body = answer.json()
        self.assertEqual(money(body["refund_amount"]), 281.20)
        rows = self.return_rows(body["id"])
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual(round(sum(amount for *_rest, amount in rows), 2), 281.20, rows)
        self.assertEqual(len({sale_item_id for sale_item_id, *_rest in rows}), 2, rows)

    def test_two_returns_one_by_one_add_up_to_what_was_paid(self):
        """Nothing is left over and nothing is paid twice: the queue empties exactly."""
        self.sell("telfast")
        self.sell("telfast", discount="14.80")

        first = self.give_back("telfast")
        second = self.give_back("telfast")

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        paid = 148.00 + 133.20
        self.assertEqual(money(first.json()["refund_amount"]) + money(second.json()["refund_amount"]), paid)

        third = self.give_back("telfast")
        self.assertEqual(third.status_code, 409, third.text)

    def test_a_strip_comes_back_at_its_share_of_the_discounted_box(self):
        """A strip is five of the box's ten tablets: half of what was paid for the box, not half the catalog price."""
        self.sell("telfast", discount="14.80")

        answer = self.give_back("telfast", quantity=1, unit="strip")

        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(money(answer.json()["refund_amount"]), 66.60)

    def test_returning_more_than_was_sold_is_still_refused(self):
        """The allowance still refuses a quantity the branch never sold."""
        self.sell("telfast")

        answer = self.give_back("telfast", quantity=2)

        self.assertEqual(answer.status_code, 409, answer.text)
        self.assertEqual(answer.json().get("code"), "return_quantity_exceeds_sales")
