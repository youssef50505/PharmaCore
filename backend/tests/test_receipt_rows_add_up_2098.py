"""The receipt's item rows add up to the receipt's own Subtotal row, and each row is the amount stored on the line.

A customer adds the item rows and then reads the Subtotal. When a line carries its own discount the paper printed the
net on the row, the gross in the Subtotal row, and the line's discount again in the Discount row - so the rows came up
one piastre short of the Subtotal, on every bill that discounted a line. The row prints the line's gross (its stored
amount plus its stored discount), the Subtotal row is the stored subtotal, and the Discount row takes every discount
off once: the table then adds up on the paper and the row is still a number the invoice stores.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rows_add_up_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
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


class ReceiptRowsAddUpTests(unittest.TestCase):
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
            meds[0].selling_price = 33.33   # 3 boxes: 99.99 gross, the piastre the line discount moves
            meds[1].selling_price = 12.34
            # the seed marks medicine exempt; this bill is about the arithmetic of a taxed one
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
        """3 x 33.33 less a piastre on the line, plus 2 x 12.34, less 1.11 on the invoice, at 14% tax."""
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
            rows = _sale_receipt_rows(stored)
            return sale, stored, rows, [row for row in rows if row[0]]
        finally:
            db.close()

    def test_the_printed_item_rows_add_up_to_the_printed_subtotal(self):
        _sale, _stored, rows, line_rows = self.sell()
        printed_lines = sum((money(row[4]) for row in line_rows), Decimal("0"))
        labels = {row[3]: row[4] for row in rows if row[3]}
        # the customer's own addition: the item rows are what the Subtotal row must equal, and the Discount row is the
        # only place a discount comes off - 99.99 + 24.68 = 124.67, then -1.12, then the VAT, then the total
        self.assertEqual(printed_lines, money(labels["Subtotal"]), rows)
        self.assertEqual(printed_lines, Decimal("124.67"), rows)
        self.assertEqual(money(labels["Subtotal"]) - money(labels["Discount"].lstrip("-"))
                         + money(labels["Tax"]), money(labels["TOTAL"].split()[0]), rows)

    def test_each_printed_line_is_the_gross_stored_on_the_line(self):
        sale, _stored, _rows, line_rows = self.sell()
        for item, row in zip(sale["items"], line_rows):
            gross = money(item["line_total"]) + money(item["discount_amount"])
            self.assertEqual(money(row[4]), gross, (item, row))
        # the discounted line is the one that moved: 99.99 before its piastre, 99.98 after it
        self.assertEqual(money(line_rows[0][4]), Decimal("99.99"), line_rows)

    def test_a_three_decimal_price_still_prints_a_row_that_multiplies_out(self):
        """33.3267 is the price shape the whole thread started from, and it has to multiply out both ways.

        Three boxes at 33.3267 are 99.9801, so the line is the exact 99.98 and the price prints at four decimals for
        3 x 33.3267 to land on it. A piastre off the line leaves the same gross 99.98 and the same printed row, with the
        piastre in the Discount row below it once: the row is the gross either way."""
        db = SessionLocal()
        try:
            original = db.get(Medicine, self.med_a).selling_price
            db.get(Medicine, self.med_a).selling_price = 33.3267
            db.commit()
        finally:
            db.close()
        try:
            for line_discount, printed_price, printed_amount in ((0, "33.3267", "99.98"), (0.01, "33.3267", "99.98")):
                r = self.c.post("/api/sales", headers=self.admin, json={
                    "branch_id": 1, "payment_method": "cash", "amount_paid": 200.0, "tax_rate": 14,
                    "items": [{"medicine_id": self.med_a, "quantity": 3, "discount_amount": line_discount}]})
                self.assertEqual(r.status_code, 200, r.text)
                db = SessionLocal()
                try:
                    stored = db.get(Sale, r.json()["id"])
                    row = [x for x in _sale_receipt_rows(stored) if x[0]][0]
                    line = stored.items[0]
                    gross = money(line.line_total) + money(line.discount_amount)
                finally:
                    db.close()
                self.assertEqual(row[3], printed_price, row)
                self.assertEqual(row[4], printed_amount, row)
                self.assertEqual(money(row[4]), gross, row)
                self.assertEqual(money(Decimal(row[3]) * Decimal(row[2].split()[0])), money(row[4]), row)
        finally:
            db = SessionLocal()
            try:
                db.get(Medicine, self.med_a).selling_price = original
                db.commit()
            finally:
                db.close()

    def test_a_discounted_line_prints_a_price_that_multiplies_out(self):
        _sale, _stored, _rows, line_rows = self.sell()
        for row in line_rows:
            qty = money(Decimal(row[2].split()[0]))
            self.assertEqual(money(Decimal(row[3]) * qty), money(row[4]), row)


if __name__ == "__main__":
    unittest.main()
