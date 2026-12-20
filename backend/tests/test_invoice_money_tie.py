"""Line x quantity, then discount, then tax: the printed line, the printed total and the stored invoice agree to the piaster.

A customer holds the receipt and the pharmacy holds the invoice. If the two disagree by a piaster the pharmacy cannot
answer for either, so this walks one awkward bill (a price with repeated thirds, a one-piaster line discount, an odd
invoice discount and 14% tax) and ties every number on the paper to the number stored.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_money_tie_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import _sale_receipt_rows  # noqa: E402


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InvoiceMoneyTieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            meds = (db.query(Medicine)
                    .filter(Medicine.requires_prescription == False,  # noqa: E712
                            Medicine.controlled_class == "",
                            Medicine.is_active == True)  # noqa: E712
                    .limit(2).all())
            cls.med_a, cls.med_b = meds[0].id, meds[1].id
            meds[0].selling_price = 33.33   # 3 boxes: 99.99, the kind of price that exposes a per-line rounding
            meds[1].selling_price = 12.34
            # Deliberate: the seed marks medicines exempt (VAT Art. 22: medicine is not taxed in Egypt), and this
            # bill is about the arithmetic of a taxed one. So the two lines are marked taxable here, on purpose.
            for med in meds[:2]:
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

    def sell(self):
        """3 x 33.33 less a piaster on the line, plus 2 x 12.34, less 1.11 on the invoice, at 14% tax."""
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 140.85,
            "tax_rate": 14,
            "discount_amount": 1.11,
            "items": [
                {"medicine_id": self.med_a, "quantity": 3, "discount_amount": 0.01},
                {"medicine_id": self.med_b, "quantity": 2},
            ]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        db = SessionLocal()
        try:
            stored = db.get(Sale, sale["id"])
            return sale, stored, _sale_receipt_rows(stored)
        finally:
            db.close()

    def test_the_stored_invoice_adds_up_from_its_own_lines(self):
        sale, stored, _rows = self.sell()
        # the subtotal is the gross of the lines, so it is the lines plus the discounts they were given (#2088):
        # 124.66 + 0.01 = 124.67, and the discounts are subtracted once, in their own column
        line_sum = sum((money(it["line_total"]) for it in sale["items"]), Decimal("0"))
        line_discounts = sum((money(it["discount_amount"]) for it in sale["items"]), Decimal("0"))
        self.assertEqual(line_sum + line_discounts, money(stored.subtotal), (sale["items"], stored.subtotal))
        self.assertEqual(money(stored.subtotal), Decimal("124.67"))
        self.assertEqual(line_sum, Decimal("124.66"))

    def test_tax_is_charged_on_what_is_left_after_the_discount(self):
        sale, stored, _rows = self.sell()
        # every discount comes off the gross subtotal: the invoice's own and the ones given on the lines (#2088)
        discounts = money(stored.discount_amount) + sum((money(it["discount_amount"]) for it in sale["items"]), Decimal("0"))
        taxable = money(stored.subtotal) - discounts
        self.assertEqual(money(stored.tax_amount), money(taxable * Decimal("0.14")))
        self.assertEqual(money(stored.total_amount), money(taxable + money(stored.tax_amount)))
        self.assertEqual(money(stored.total_amount), Decimal("140.85"))

    def test_the_printed_total_is_the_stored_total(self):
        sale, stored, rows = self.sell()
        labels = {r[3]: r[4] for r in rows if r[3]}
        # the paper shows one Discount row carrying every discount, so the customer sees the piaster they were let off
        all_discounts = money(stored.discount_amount) + sum((money(it["discount_amount"]) for it in sale["items"]),
                                                            Decimal("0"))
        self.assertEqual(labels["Subtotal"], f"{money(stored.subtotal):.2f}")
        self.assertEqual(labels["Discount"], f"-{all_discounts:.2f}")
        self.assertEqual(labels["Tax"], f"{money(stored.tax_amount):.2f}")
        self.assertEqual(labels["TOTAL"], f"{money(stored.total_amount):.2f} EGP")

    def test_each_printed_line_is_its_stored_line(self):
        """The row prints the line's gross: its stored amount plus the discount stored on it.

        It used to print `line_total` alone (net), which is why the item rows came up a piastre short of the Subtotal
        row on a discounted line; the Subtotal row is the gross of the lines, so the row is the gross too (#2098)."""
        sale, _stored, rows = self.sell()
        printed_amounts = [r[4] for r in rows if r[0]][:2]  # a line row is the one that starts with the medicine name
        stored_amounts = [f"{money(it['line_total']) + money(it['discount_amount']):.2f}" for it in sale["items"]]
        self.assertEqual(printed_amounts, stored_amounts, rows)

    def test_the_line_discount_is_inside_the_line_it_was_given_on(self):
        sale, _stored, _rows = self.sell()
        first = sale["items"][0]
        self.assertEqual(money(first["line_total"]),
                         money(Decimal("99.99") - money(first["discount_amount"])))

    def test_returning_the_whole_bill_gives_back_exactly_what_was_paid(self):
        sale, stored, _rows = self.sell()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin, json={
            "items": [{"sale_item_id": it["id"], "quantity": it["quantity"]} for it in sale["items"]],
            "reason": "customer changed his mind"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(money(r.json()["refund_amount"]), money(stored.total_amount))

    def test_a_partial_return_then_the_rest_still_adds_up_to_the_bill(self):
        sale, stored, _rows = self.sell()
        first = sale["items"][0]
        part = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin, json={
            "items": [{"sale_item_id": first["id"], "quantity": 1}], "reason": "one box back"})
        self.assertEqual(part.status_code, 200, part.text)
        rest_items = [{"sale_item_id": first["id"], "quantity": first["quantity"] - 1}]
        rest_items += [{"sale_item_id": it["id"], "quantity": it["quantity"]} for it in sale["items"][1:]]
        rest = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin, json={
            "items": rest_items, "reason": "the rest"})
        self.assertEqual(rest.status_code, 200, rest.text)
        total_refunded = money(part.json()["refund_amount"]) + money(rest.json()["refund_amount"])
        self.assertEqual(total_refunded, money(stored.total_amount))


if __name__ == "__main__":
    unittest.main()
