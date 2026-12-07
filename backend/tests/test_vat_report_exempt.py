"""The VAT return's taxable base is read from the invoice's lines, not from its total (#1915).

A bill of one exempt medicine at 100.00 and one taxable at 100.00, with 14% VAT, charges 14.00 and totals 214.00 -
#1683 made the sale and the receipt say so line by line. The monthly VAT report still took the taxable base from the
invoice: `total - tax`, which is 200.00 for that bill. So the month reported 200.00 of taxable sales against 14.00 of
tax - an effective 7% on a 14% sale - and it had no field in which the exempt 100.00 could be stated at all.

Hand arithmetic for the mixed bill: 100.00 taxable + 100.00 exempt = 200.00 net, tax 14.00, total 214.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatex_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 've.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class VatReportExemptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="VEX-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                             tax_treatment="shop", tax_reason_code="shop_default")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="VEX-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "VEX-B1"), (exempt, "VEX-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50, loose_units=0,
                                     initial_quantity=50, purchase_price=40,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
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

    def _sell(self, items, discount=0.0):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "discount_amount": discount,
            "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _vat(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _mixed(self):
        return self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                           {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}])

    def test_a_mixed_bill_reports_its_exempt_line_as_exempt(self):
        """The defect: 200.00 of taxable sales against 14.00 of tax - 7% on a 14% sale."""
        before = self._vat()
        sale = self._mixed()
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        after = self._vat()
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 100.00, places=2,
                               msg="only the taxable line is taxable: 100.00, never the invoice's 200.00")
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 100.00, places=2,
                               msg="the exempt line is stated as exempt, in a field of its own")
        self.assertAlmostEqual(float(after["tax_collected"]) - float(before["tax_collected"]), 14.00, places=2)
        self.assertAlmostEqual(float(after["net_taxable_sales"]) - float(before["net_taxable_sales"]), 100.00, places=2,
                               msg="the second name for the same figure does not say 200.00")

    def test_the_three_parts_add_up_to_the_months_net_sales(self):
        """Nothing is counted twice and nothing goes missing: taxable + exempt + zero = the invoice's net."""
        before = self._vat()
        sale = self._mixed()
        after = self._vat()
        net = float(sale["total_amount"]) - float(sale["tax_amount"])
        parts = sum(float(after[k]) - float(before[k]) for k in ("taxable_sales", "exempt_sales", "zero_rated_sales"))
        self.assertAlmostEqual(parts, net, places=2, msg=f"the split must cover the sale's net: {after}")

    def test_a_taxable_only_bill_reports_no_exemption(self):
        before = self._vat()
        self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 2}])
        after = self._vat()
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 200.00, places=2)
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 0.00, places=2)

    def test_returning_the_exempt_line_takes_it_out_of_the_exempt_base(self):
        """A refund leaves the bucket it came out of (#1915).

        The mixed bill is 100.00 taxable + 100.00 exempt with 14.00 of VAT. The customer gives the exempt line back:
        the refund is 100.00 (no VAT to hand back), the exempt base falls to nothing and the taxable base stays at
        100.00 with its 14.00 of tax. Taking the whole refund off the taxable base would report 0.00 of taxable
        sales against 14.00 of tax."""
        before = self._vat()
        sale = self._mixed()
        line = self._line_id(sale["id"], "EXEMPT-MED")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertAlmostEqual(float(after["refunded_sales"]) - float(before["refunded_sales"]), 100.00, places=2,
                               msg="an exempt line hands back its 100.00 and no VAT with it")
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 100.00, places=2,
                               msg="the taxable base is the taxable line, untouched by an exempt return")
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 0.00, places=2,
                               msg="the exempt line came back: the month has no exempt sales left")
        self.assertAlmostEqual(float(after["tax_collected"]) - float(before["tax_collected"]), 14.00, places=2)
        self.assertAlmostEqual(float(after["net_taxable_sales"]) - float(before["net_taxable_sales"]), 100.00,
                               places=2, msg="the taxable base is 100.00, not 114.00")

    def test_returning_the_taxable_line_takes_it_out_of_the_taxable_base(self):
        """The other side of the same rule: a taxable line's refund lowers the taxable base by its net, 100.00, and
        the 14.00 of VAT goes back through `tax_refunded` - never 114.00 off the base."""
        before = self._vat()
        sale = self._mixed()
        line = self._line_id(sale["id"], "TAXABLE-ITEM")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 0.00, places=2,
                               msg="the taxable line went back: no taxable sales left from that bill")
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 100.00, places=2,
                               msg="the exempt line was not returned and stays in the exempt base")
        self.assertAlmostEqual(float(after["tax_refunded"]) - float(before["tax_refunded"]), 14.00, places=2,
                               msg="the VAT on the returned line comes back as VAT, not as sales")
        self.assertAlmostEqual(float(after["net_taxable_sales"]) - float(before["net_taxable_sales"]), 0.00,
                               places=2, msg="the taxable base falls by the line's net, so nothing of it is left")

    def _vat_treat(self):
        r = self.c.get("/api/reports/vat-by-treatment", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_discounted_invoice_reports_the_base_its_tax_was_charged_on(self):
        """#1942: 100.00 taxable + 100.00 exempt with a 20.00 invoice discount. The discount is spread over the two lines
        by their net, so the taxable line is charged on 90.00 and carries 12.60 of VAT. Both VAT books have to print
        90.00 of taxable turnover - not the pre-discount 100.00, which would read 12.60 on 100.00 as 12.6% on a 14%
        sale."""
        before_vat, before_treat = self._vat(), self._vat_treat()
        sale = self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                           {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}], discount=20.0)
        self.assertAlmostEqual(float(sale["tax_amount"]), 12.60, places=2, msg="14% of the 90.00 left after the line's share of the discount")
        after_vat, after_treat = self._vat(), self._vat_treat()
        self.assertAlmostEqual(float(after_vat["taxable_sales"]) - float(before_vat["taxable_sales"]), 90.00, places=2,
                               msg="the month's taxable base is the 90.00 the tax was charged on")
        self.assertAlmostEqual(float(after_vat["exempt_sales"]) - float(before_vat["exempt_sales"]), 90.00, places=2)
        self.assertAlmostEqual(float(after_vat["tax_collected"]) - float(before_vat["tax_collected"]), 12.60, places=2)
        self.assertAlmostEqual(float(after_treat["taxable_turnover"]) - float(before_treat["taxable_turnover"]), 90.00,
                               places=2, msg="the treatment book prints the same base as the monthly one")
        self.assertAlmostEqual(float(after_treat["exempt_turnover"]) - float(before_treat["exempt_turnover"]), 90.00,
                               places=2)
        self.assertAlmostEqual(float(after_treat["output_vat"]) - float(before_treat["output_vat"]), 12.60, places=2)

    def test_a_return_leaves_the_treatment_it_was_sold_under_in_the_treatment_book(self):
        """#1941: the treatment book never subtracted a return. Giving the exempt line back must leave no exempt
        turnover, keep the taxable 100.00 and hand back the 14.00 it took."""
        before = self._vat_treat()
        sale = self._mixed()
        line = self._line_id(sale["id"], "EXEMPT-MED")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat_treat()
        self.assertAlmostEqual(float(after["exempt_turnover"]) - float(before["exempt_turnover"]), 0.00, places=2,
                               msg="the exempt line came back: no exempt turnover is left from that bill")
        self.assertAlmostEqual(float(after["taxable_turnover"]) - float(before["taxable_turnover"]), 100.00, places=2,
                               msg="the taxable line was not returned and keeps its 100.00")
        self.assertAlmostEqual(float(after["output_vat"]) - float(before["output_vat"]), 14.00, places=2,
                               msg="the VAT of the bill is still owed: only the exempt line went back")

    def test_the_two_vat_reports_print_the_same_book(self):
        """The QC read one month twice on the same database and got two books: /api/reports/vat said 6368.50 of
        taxable sales, /api/reports/vat-by-treatment said 5388.50, and 28.70 of tax against 111.30. One shop has one
        VAT book. The two reports now read the same function, so on a month that carries a discount and a return their
        four figures have to agree to the piastre."""
        sale = self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                           {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}], discount=20.0)
        line = self._line_id(sale["id"], "EXEMPT-MED")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={month}-01&date_to={clock.today().isoformat()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        book, month_book = r.json(), self._vat()
        self.assertAlmostEqual(float(month_book["taxable_sales"]), float(book["taxable_turnover"]), places=2,
                               msg=f"the two reports disagree on taxable turnover: {month_book} vs {book}")
        self.assertAlmostEqual(float(month_book["exempt_sales"]), float(book["exempt_turnover"]), places=2,
                               msg=f"the two reports disagree on exempt turnover: {month_book} vs {book}")
        self.assertAlmostEqual(float(month_book["zero_rated_sales"]), float(book["zero_rated_turnover"]), places=2,
                               msg=f"the two reports disagree on zero-rated turnover: {month_book} vs {book}")
        self.assertAlmostEqual(float(month_book["net_tax_due"]), float(book["output_vat"]), places=2,
                               msg=f"the two reports disagree on the VAT itself: {month_book} vs {book}")

    def _line_id(self, sale_id, name_en):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id,
                                                SaleItem.medicine_id == med_id).first()[0]
        finally:
            db.close()

    def test_the_day_row_carries_the_same_split_as_the_month(self):
        """The daily rows and the month add up: the day the bill was rung gets its own 100.00 of each."""
        def today_row(v):
            row = next((d for d in v["days"] if d["date"] == clock.today().isoformat()), None)
            self.assertIsNotNone(row, f"the month has a row for today: {v['days']}")
            return row

        before = today_row(self._vat())
        self._mixed()
        after = today_row(self._vat())
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 100.00, places=2)
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 100.00, places=2)
        self.assertAlmostEqual(float(after["tax_collected"]) - float(before["tax_collected"]), 14.00, places=2)


if __name__ == "__main__":
    unittest.main()
