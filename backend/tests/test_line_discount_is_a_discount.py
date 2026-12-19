"""A discount is a discount, whether the cashier put it on the line or on the invoice.

Measured on `af3d5eba`: two lines whose gross is 75.00, discounted 7.50.

| | 7.50 on the lines | 7.50 on the invoice |
|---|---|---|
| `Sale.discount_amount` | 0 | 7.50 |
| `Sale.subtotal` | 67.50 | 75.00 |
| receipt | `Subtotal 67.50` / `TOTAL 67.50`, no Discount row | `Subtotal 75.00` / `Discount -7.50` / `TOTAL 67.50` |
| employee report `discounts` | 0.00 | 7.50 |

The total and the VAT base were right in both; what went missing was the discount itself. The line route is the one the
till screen uses (`POSPage` sends `discount_amount` per line), so the shop's own books under-reported every line
discount it gave, and the customer's paper never said they got one.

This file walks both routes through the API and demands the same row, the same paper and the same report.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_linedisc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'linedisc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.integrity import _sales_money  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import _sale_receipt_rows  # noqa: E402
from support import login_headers  # noqa: E402

GROSS = Decimal("75.00")
DISCOUNT = Decimal("7.50")
NET = Decimal("67.50")


class LineDiscountTests(unittest.TestCase):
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
            meds = (db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                              Medicine.controlled_class == "")
                    .order_by(Medicine.id).limit(2).all())
            # two boxes at 36.00 and 39.00: a gross of 75.00, and a per-line discount that splits cleanly
            for med, price in zip(meds, ("36.00", "39.00")):
                med.selling_price = float(price)
                med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.meds = [(m.id, m.selling_price) for m in meds]
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, opened.status_code, opened.text)

    # --- the two routes -------------------------------------------------------------------

    def sell(self, line_discounts=None, invoice_discount="0"):
        items = []
        for (med_id, _price), disc in zip(self.meds, line_discounts or ("0", "0")):
            items.append({"medicine_id": med_id, "quantity": 1, "discount_amount": disc})
        made = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "discount_amount": invoice_discount, "items": items})
        self.assertEqual(200, made.status_code, made.text)
        return made.json()["id"]

    def sale(self, sale_id):
        db = SessionLocal()
        try:
            return db.query(Sale).filter(Sale.id == sale_id).one()
        finally:
            db.close()

    def line_side(self, sale_id):
        """What the invoice's lines carry as their own discount, read inside a session."""
        db = SessionLocal()
        try:
            return sum(float(i.discount_amount or 0)
                       for i in db.query(SaleItem).filter(SaleItem.sale_id == sale_id).all())
        finally:
            db.close()

    def rows(self, sale_id):
        db = SessionLocal()
        try:
            return _sale_receipt_rows(db.query(Sale).filter(Sale.id == sale_id).one())
        finally:
            db.close()

    # --- the same row on both routes ------------------------------------------------------

    def test_a_line_discount_and_an_invoice_discount_produce_the_same_row(self):
        on_lines = self.sale(self.sell(line_discounts=("3.75", "3.75")))
        on_invoice = self.sale(self.sell(invoice_discount="7.50"))

        for sale, route in ((on_lines, "lines"), (on_invoice, "invoice")):
            self.assertEqual(float(GROSS), float(sale.subtotal), f"{route}: subtotal is the gross the customer was shown")
            # each discount stays in its own column: the lines' own on `SaleItem.discount_amount`, the invoice's on
            # `Sale.discount_amount`. What the shop counts as a discount is the two added up (#2088).
            line_side = self.line_side(sale.id)
            self.assertEqual(float(DISCOUNT), float(sale.discount_amount) + line_side,
                             f"{route}: the discount is recorded as a discount")
            self.assertEqual(float(DISCOUNT), line_side if route == "lines" else float(sale.discount_amount),
                             f"{route}: the discount sits in the column it was given in")
            self.assertEqual(float(NET), float(sale.total_amount), f"{route}: the total is unchanged")
            # the VAT base is the same on both routes and this change must not move it
            self.assertEqual(float(on_lines.tax_amount), float(sale.tax_amount), f"{route}: the tax did not move")

    def test_both_receipts_print_the_discount_row(self):
        for sale_id in (self.sell(line_discounts=("3.75", "3.75")), self.sell(invoice_discount="7.50")):
            rows = self.rows(sale_id)
            by_label = {r[3]: r[4] for r in rows if len(r) > 4}
            self.assertEqual("75.00", by_label.get("Subtotal"), rows)
            self.assertEqual("-7.50", by_label.get("Discount"), rows)
            self.assertEqual("67.50 EGP", by_label.get("TOTAL"), rows)

    def _report_discounts(self):
        r = self.c.get("/api/reports/employee-sales", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return float(r.json()["totals"]["discounts"])

    def test_the_employee_report_counts_the_discount_on_both_routes(self):
        # the demo seed already sold things at a discount: the report is read as a delta, so this asks about the two
        # invoices this test made and nothing else
        before = self._report_discounts()
        self.sell(line_discounts=("3.75", "3.75"))
        self.sell(invoice_discount="7.50")
        after = self._report_discounts()
        self.assertAlmostEqual(15.00, after - before, places=2,
                               msg="7.50 on the lines and 7.50 on the invoice are both discounts")

    def test_the_integrity_check_accepts_both_routes(self):
        self.sell(line_discounts=("3.75", "3.75"))
        self.sell(invoice_discount="7.50")
        db = SessionLocal()
        try:
            bad_total, bad_lines = _sales_money(db)
        finally:
            db.close()
        self.assertEqual([], bad_total, "total must equal subtotal - discount + tax on both routes")
        self.assertEqual([], bad_lines, "subtotal must be the sum of its lines on both routes")

    # --- the edge the till can reach ------------------------------------------------------

    def test_a_line_discounted_to_nothing_still_says_so_on_the_paper(self):
        sale_id = self.sell(line_discounts=("36.00", "39.00"))  # the whole basket given away
        sale = self.sale(sale_id)
        self.assertEqual(float(GROSS), float(sale.subtotal))
        self.assertEqual(0.0, float(sale.discount_amount), "the lines' own discount is not the invoice's")
        self.assertEqual(float(GROSS), self.line_side(sale_id))
        self.assertEqual(0.0, float(sale.total_amount))
        by_label = {r[3]: r[4] for r in self.rows(sale_id) if len(r) > 4}
        self.assertEqual("-75.00", by_label.get("Discount"), "a 100% discount is a discount, not an empty paper")
        self.assertEqual("0.00 EGP", by_label.get("TOTAL"))


if __name__ == "__main__":
    unittest.main()
