"""Whatever a report splits per medicine must add up to the invoice, to the piaster.

A line's own discount lives on `SaleItem.discount_amount` and is already off its `line_total`; the invoice's own
lives on `Sale.discount_amount`. A report that spreads the invoice discount over the lines has to come back to the
invoice's net, and one that spreads the wrong figure - or both at once - takes the line discount off twice: on the
broken head a Betadine line of 76.00 with 7.60 off it plus a Telfast line of 148.00 read 66.00 + 142.80 = 208.80
against an invoice net of 216.40.

This is the guard for that: the same two lines discounted three ways - on the line, on the invoice, on both - and the
report's revenue gain has to equal that invoice's net to the piaster.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_addsup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'addsup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DiscountsAddUpTests(unittest.TestCase):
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
            for med, price in zip(meds, ("76.00", "148.00")):
                med.selling_price = float(price)
                med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.meds = [m.id for m in meds]
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(200, opened.status_code, opened.text)

    def sell(self, line_discount=None, invoice_discount="0"):
        """76.00 and 148.00, with the discount on the line, on the invoice, or on both."""
        items = [{"medicine_id": self.meds[0], "quantity": 1},
                 {"medicine_id": self.meds[1], "quantity": 1}]
        if line_discount:
            items[0]["discount_amount"] = line_discount
        made = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "discount_amount": invoice_discount, "items": items})
        self.assertEqual(200, made.status_code, made.text)
        return made.json()["id"]

    def revenue_by_medicine(self):
        r = self.c.get("/api/reports/sales-by-medicine", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        rows = body.get("rows") or body.get("medicines") or []
        return {str(row.get("name_en") or row.get("medicine_name_en")): float(row["revenue"]) for row in rows}

    def invoice_net(self, sale_id):
        db = SessionLocal()
        try:
            sale = db.query(Sale).filter(Sale.id == sale_id).one()
            return float(sale.total_amount) - float(sale.tax_amount)
        finally:
            db.close()

    def test_sales_by_medicine_adds_up_to_the_invoice_net(self):
        """Three invoices, three shapes of discount, and every one of them has to come back to its own net.

        The seeded demo data already sold things, so each case is measured as a delta: what the report gained is
        what this invoice put there."""
        cases = {
            "a discount on the line only": dict(line_discount="7.60"),
            "a discount on the invoice only": dict(invoice_discount="10.00"),
            "both at once": dict(line_discount="7.60", invoice_discount="10.00"),
        }
        for label, kwargs in cases.items():
            with self.subTest(label):
                before = self.revenue_by_medicine()
                sale_id = self.sell(**kwargs)
                after = self.revenue_by_medicine()
                gained = sum(after.get(k, 0.0) - before.get(k, 0.0) for k in set(before) | set(after))
                self.assertAlmostEqual(self.invoice_net(sale_id), gained, places=2,
                                       msg=f"{label}: the report must add up to the invoice")

    def test_the_employee_report_still_counts_every_discount(self):
        before = float(self.c.get("/api/reports/employee-sales", headers=self.h).json()["totals"]["discounts"])
        self.sell(line_discount="7.60", invoice_discount="10.00")
        after = float(self.c.get("/api/reports/employee-sales", headers=self.h).json()["totals"]["discounts"])
        self.assertAlmostEqual(17.60, after - before, places=2)


if __name__ == "__main__":
    unittest.main()
