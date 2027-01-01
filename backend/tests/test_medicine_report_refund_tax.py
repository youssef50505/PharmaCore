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




from decimal import Decimal  # noqa: E402
from app.shared.values import D  # noqa: E402


class MedicineReportRefundTaxTests(unittest.TestCase):
    """A return comes off the medicine report by the VAT the returned line carried, not by a share of the invoice's.

    The report used to pro-rate the invoice tax over the refund (`tax * refund / total`), which is the rule #1802
    put on the printed slip and #1927 took out of the VAT report: a returned exempt line kept a slice of the
    invoice's VAT as revenue, and the same return was worth one number to the ledger and another to this report.
    Measured on `edb7b0ad` (main) - before #1927 and before #1939, so the refund amount here is the pre-#1939
    90.59 rather than the 90.00 that fix pays; these tests pin the rule, not that figure."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="MRT-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="MRT-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "MRT-B1"), (exempt, "MRT-B2")):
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

    def _money(self, value):
        return D(value).quantize(Decimal("0.01"))

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _line_id(self, sale_id, name_en):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id, SaleItem.medicine_id == med_id).first()[0]
        finally:
            db.close()

    def _mixed(self, discount=0.0):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "discount_amount": discount,
            "items": [{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                      {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def _report(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/sales-by-medicine?date_from={month}-01&date_to={clock.today().isoformat()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json().get("rows") or r.json().get("items") or []
        return {row["name_en"]: self._money(row["revenue"]) for row in rows}

    def _return_line(self, sale, name_en):
        line = self._line_id(sale["id"], name_en)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_returned_exempt_line_takes_its_own_tax_off_the_report(self):
        """The exempt line carries no VAT, so the whole refund comes off its revenue: 90.59, never 84.66."""
        sale = self._mixed(discount=20.0)
        after_sale = self._report()
        paid_back = self._money(self._return_line(sale, "EXEMPT-MED")["refund_amount"])
        after_return = self._report()
        self.assertEqual(self._money(after_sale["EXEMPT-MED"] - after_return["EXEMPT-MED"]), paid_back,
                         f"the report takes the refund's own net off the exempt medicine: {paid_back}, not a "
                         f"pro-rated share of the invoice's VAT")

    def test_the_report_and_the_ledger_take_the_same_amount_off(self):
        """One return, one number: what the ledger books and what the medicine report takes off are the same."""
        from app.models.sales_pos import SaleReturn
        from app.shared.values import refund_tax
        sale = self._mixed(discount=20.0)
        before = self._report()
        ret = self._return_line(sale, "EXEMPT-MED")
        after = self._report()
        db = SessionLocal()
        try:
            row = db.query(SaleReturn).filter(SaleReturn.id == ret["id"]).first()
            ledger_net = D(row.refund_amount) - refund_tax(row, row.sale)
        finally:
            db.close()
        self.assertEqual(self._money(sum(before.values()) - sum(after.values())), self._money(ledger_net),
                         "the report and the ledger disagree about what one return took off revenue")

    def test_a_returned_taxed_line_keeps_its_own_vat_out_of_revenue(self):
        """The taxed line comes off revenue by its net (89.41), not by the refund minus a share of the invoice's VAT."""
        sale = self._mixed(discount=20.0)
        after_sale = self._report()
        ret = self._return_line(sale, "TAXABLE-ITEM")
        after_return = self._report()
        self.assertEqual(self._money(after_sale["TAXABLE-ITEM"] - after_return["TAXABLE-ITEM"]),
                         self._money(ret["net_amount"]),
                         f"the report takes the return's own net off the taxed medicine: {ret['net_amount']}")
        self.assertEqual(self._money(ret["tax_amount"]), Decimal("12.60"),
                         "the returned taxed line carries its own 12.60 of VAT, which the report must leave out")
