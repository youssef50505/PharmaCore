"""The refusals a cashier meets while ringing a sale speak Arabic, and say what to do next.

Each of these stops a sale mid-transaction, with the customer at the counter: an empty cart, a payment short of the
bill, a credit sale with no customer, the same medicine on two lines, a prescription detail for a medicine that is not
on the sale, and a quantity or unit the medicine cannot be sold in. The till shows the server's detail verbatim, so
each now answers Arabic first and keeps the server's English after it in brackets (#1537's shape).

Where the refusal knows a number - how much is short - the sentence carries it, because that is what the cashier has
to say to the customer. Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salear_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salear.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")
RX = {"prescription_no": "RX-1", "patient_name": "Ali Hassan", "patient_national_id": "29001010101010",
      "prescriber_name": "Dr Sara", "prescriber_license": "L-77"}


class SalePathRefusalsSpeakArabic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            meds = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                             Medicine.selling_price > 0).limit(2).all()
            cls.plain_id, cls.ctrl_id = meds[0].id, meds[1].id
            cls.price = float(meds[0].selling_price)
            meds[1].controlled_class = "narcotic"
            cls.branch_id = db.query(Branch).first().id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h,
                          json={"branch_id": cls.branch_id, "opening_cash": 500}).status_code in (200, 400)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, items, **extra):
        body = {"branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 100000, "items": items}
        body.update(extra)
        return self.c.post("/api/sales", headers=self.h, json=body)

    def assert_arabic(self, r, code):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        return detail

    def test_an_empty_cart_says_to_add_a_line(self):
        detail = self.assert_arabic(self.sell([]), "sale_cart_empty")
        self.assertIn("صنف", detail, f"the sentence has to say to add a line: {detail}")
        self.assertIn("Cart cannot be empty", detail, f"the English is kept: {detail}")

    def test_a_short_payment_says_how_much_is_missing(self):
        gross = round(self.price * 2, 2)
        short = round(gross - 5, 2)
        r = self.sell([{"medicine_id": self.plain_id, "quantity": 2}], amount_paid=short)
        detail = self.assert_arabic(r, "payment_insufficient")
        self.assertIn(f"{short:.2f}", detail, f"what was paid is not in the sentence: {detail}")
        self.assertIn(f"{gross:.2f}", detail, f"the bill is not in the sentence: {detail}")
        self.assertIn("5.00", detail, f"how much is missing is not in the sentence: {detail}")
        self.assertIn("Amount paid is less than total amount", detail, f"the English is kept: {detail}")

    def test_a_credit_sale_without_a_customer_says_what_to_do(self):
        detail = self.assert_arabic(
            self.sell([{"medicine_id": self.plain_id, "quantity": 1}], payment_method="credit", amount_paid=0),
            "credit_needs_customer")
        self.assertIn("عميل", detail, f"the sentence has to name the customer: {detail}")
        self.assertIn("A credit sale needs a registered customer", detail, f"the English is kept: {detail}")

    def test_the_same_medicine_on_two_lines_says_to_add_them_together(self):
        line = {"medicine_id": self.plain_id, "quantity": 1, "unit": "box"}
        detail = self.assert_arabic(self.sell([line, dict(line)]), "sale_duplicate_line")
        self.assertIn("سطر", detail, f"the sentence has to say to put them on one line: {detail}")
        self.assertIn("Each medicine can appear once per unit", detail, f"the English is kept: {detail}")

    def test_a_prescription_for_a_medicine_not_on_the_sale_says_so(self):
        detail = self.assert_arabic(
            self.sell([{"medicine_id": self.plain_id, "quantity": 1}],
                      controlled_dispensing={str(self.ctrl_id): RX}),
            "medicine_not_in_sale")
        self.assertIn("الفاتورة", detail, f"the sentence has to name the invoice: {detail}")
        self.assertIn("This medicine is not on that sale", detail, f"the English is kept: {detail}")

    def test_a_quantity_of_zero_says_the_quantity_must_be_above_zero(self):
        # the till asks this route for the line price as the cashier types: a zero quantity is refused there, before
        # a sale is ever built, so this is the route that carries the sentence
        r = self.c.get(f"/api/sales/line-price?medicine_id={self.plain_id}&branch_id={self.branch_id}"
                       f"&quantity=0&unit=box", headers=self.h)
        detail = self.assert_arabic(r, "quantity_invalid")
        self.assertIn("صفر", detail, f"the sentence has to say above zero: {detail}")
        self.assertIn("Quantity must be greater than zero", detail, f"the English is kept: {detail}")

    def test_a_unit_the_medicine_is_not_sold_in_names_the_three_units(self):
        # the voucher path (a recall return, not a sale return) reads the unit off the line itself, so this is the
        # route that carries the sentence; a sale return refuses a bad unit with return_unit_invalid instead
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.plain_id, "quantity": 1, "unit": "bottle"}],
        })
        detail = self.assert_arabic(r, "quantity_invalid")
        for word in ("علبة", "شريط", "قرص"):
            self.assertIn(word, detail, f"the sentence has to name the unit {word}: {detail}")
        self.assertIn("Unit must be box, strip or tablet", detail, f"the English is kept: {detail}")


if __name__ == "__main__":
    unittest.main()
