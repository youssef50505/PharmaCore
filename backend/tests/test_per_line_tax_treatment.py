"""A mixed basket is taxed line by line (#1683).

A pharmacy sells VAT-exempt medicine beside taxable supplements. Today one shop rate is applied to the whole
discounted subtotal, so an exempt line is charged the shop's VAT - and the e-invoice declares it at that rate.
This is the failing test from the ticket, written against the numbers its own steps produce: two 100.00 items, one
carrying an exempt EGS code, at a 14% shop rate, must charge 14.00 of VAT and not 28.00. Isolated temporary SQLite.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_linetax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import clock  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.values import D  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PerLineTaxTreatment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="PHC-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="PHC-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "TAX-B1"), (exempt, "TAX-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50, loose_units=0,
                                     initial_quantity=50, purchase_price=40, expiry_date=clock.today() + timedelta(days=300),
                                     status="active"))
            db.commit()
            cls.plain_id, cls.exempt_id = plain.id, exempt.id
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, lines):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "items": lines,
        })

    def test_an_exempt_line_is_not_taxed_with_the_taxable_one(self):
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 1},
                        {"medicine_id": self.exempt_id, "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        # 100.00 taxable at 14% = 14.00; 100.00 exempt = 0.00
        self.assertEqual(float(sale["tax_amount"]), 14.0,
                         "the exempt medicine was charged the shop's VAT with the taxable item")
        self.assertEqual(float(sale["total_amount"]), 214.0)

    def test_a_basket_of_shop_rate_lines_is_unchanged(self):
        """Nothing moves for a shop that has not classified anything: this is today's arithmetic, pinned."""
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 4}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        sale = sale.get("sale", sale)
        self.assertEqual(float(sale["subtotal"]), 400.0)
        self.assertEqual(float(sale["tax_amount"]), 56.0, "400.00 at 14%")
        self.assertEqual(float(sale["total_amount"]), 456.0)


    def test_an_all_shop_basket_with_a_discount_keeps_todays_figure_to_the_piastre(self):
        """The old way, computed here from the inputs: net subtotal less the discount, times the rate, half-up."""
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 3}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        net = Decimal(str(sale["subtotal"]))
        disc = Decimal("7.77")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "discount_amount": float(disc),
            "items": [{"medicine_id": self.plain_id, "quantity": 3}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        taxable = max(Decimal("0"), net - disc)
        old_tax = (taxable * Decimal("14") / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(Decimal(str(sale["tax_amount"])), old_tax, "the invoice tax moved off today's formula")
        self.assertEqual(Decimal(str(sale["total_amount"])), taxable + old_tax)
        rows = self._rows(sale["id"])
        self.assertEqual(sum((D(row["tax_amount"]) for row in rows), Decimal("0")), old_tax,
                         "the line taxes no longer add up to the invoice tax")

    def test_a_line_discounted_to_nothing_takes_no_tax(self):
        """A zero taxable line must never be handed a piastre of the remainder, or an exempt line would get a tax row."""
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": self.plain_id, "quantity": 1, "discount_amount": 100.0},
                      {"medicine_id": self.exempt_id, "quantity": 1}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        self.assertEqual(Decimal(str(sale["tax_amount"])), Decimal("0.00"))
        rows = {row["medicine_id"]: row for row in self._rows(sale["id"])}
        self.assertEqual(D(rows[self.plain_id]["tax_amount"]), Decimal("0"), "a line discounted to nothing was taxed")

    def test_a_sale_sold_before_the_rate_changed_does_not_move(self):
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 2}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        before = (Decimal(str(sale["tax_amount"])), Decimal(str(sale["total_amount"])))
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            row.value = "30"
            db.commit()
        finally:
            db.close()
        try:
            from app.models import Sale
            db = SessionLocal()
            try:
                row = db.query(Sale).filter(Sale.id == sale["id"]).first()
                got = (Decimal(str(row.tax_amount)), Decimal(str(row.total_amount)))
            finally:
                db.close()
            self.assertEqual(got, before, "a past sale moved when the shop rate changed")
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first().value = "14"
                db.commit()
            finally:
                db.close()


    def test_a_return_refunds_off_the_sale_and_never_off_the_catalogue(self):
        """A line sold before this change has no treatment snapshot, and a line sold after one does. Both refund their
        share of what the customer actually paid; neither multiplies anything by the shop's rate as it stands today.
        """
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 1},
                        {"medicine_id": self.exempt_id, "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        paid = Decimal(str(sale["total_amount"]))
        from app.models import SaleItem
        db = SessionLocal()
        try:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"],
                                             SaleItem.medicine_id == self.exempt_id).first()
            # the pre-change shape: no snapshot at all
            line.tax_treatment = None; line.tax_reason_code = None; line.tax_rate_pct = None; line.tax_amount = None
            db.commit()
            line_id = line.id
        finally:
            db.close()
        # the shop's rate moves after the sale: nothing about that sale may follow it
        db = SessionLocal()
        try:
            db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first().value = "30"
            db.commit()
        finally:
            db.close()
        try:
            got = self.c.post(f"/api/sales/{sale['id']}/return-preview", headers=self.h,
                              json={"items": [{"sale_item_id": line_id, "quantity": 1, "unit": "box"}]})
            self.assertEqual(got.status_code, 200, got.text)
            refund = Decimal(str(got.json()["refund_amount"]))
            share = (paid * Decimal("100") / Decimal("200")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            self.assertEqual(refund, share, "the refund did not come off the sale's own figures")
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first().value = "14"
                db.commit()
            finally:
                db.close()


    def test_the_invoice_figure_is_the_sum_of_its_lines(self):
        """The report and the 2100 credit read `sales.tax_amount`; the lines are what the treatment is defended with.
        If those two ever disagree, the VAT return and the ledger are describing different documents."""
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 2},
                        {"medicine_id": self.exempt_id, "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json(); sale = sale.get("sale", sale)
        rows = self._rows(sale["id"])
        self.assertEqual(sum((D(row["tax_amount"]) for row in rows), Decimal("0")),
                         Decimal(str(sale["tax_amount"])))
        exempt = next(row for row in rows if row["medicine_id"] == self.exempt_id)
        self.assertEqual(exempt["tax_treatment"], "exempt")
        self.assertEqual(D(exempt["tax_amount"]), Decimal("0"))


    def test_the_vat_report_splits_turnover_by_treatment(self):
        from app.core import clock
        today = clock.today()
        url = f"/api/reports/vat-by-treatment?date_from={today}&date_to={today}"
        before = self.c.get(url, headers=self.h).json()  # the demo seed has sales in the window
        r = self._sell([{"medicine_id": self.plain_id, "quantity": 2},
                        {"medicine_id": self.exempt_id, "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        got = self.c.get(url, headers=self.h)
        self.assertEqual(got.status_code, 200, got.text)
        body = got.json()
        delta = lambda k: Decimal(str(body[k])) - Decimal(str(before[k]))  # noqa: E731
        self.assertEqual(delta("taxable_turnover"), Decimal("200"))
        self.assertEqual(delta("exempt_turnover"), Decimal("100"))
        self.assertEqual(delta("output_vat"), Decimal("28"), "200.00 at 14%")
        self.assertEqual(delta("zero_rated_turnover"), Decimal("0"))

    def _rows(self, sale_id):
        from app.models import SaleItem
        db = SessionLocal()
        try:
            return [{"medicine_id": i.medicine_id, "tax_amount": i.tax_amount, "tax_treatment": i.tax_treatment}
                    for i in db.query(SaleItem).filter(SaleItem.sale_id == sale_id).all()]
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
