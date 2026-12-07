"""The daily close carries the VAT, and the figure is the one the return file will show (#2121).

The drawer's `figures` had 18 keys and none of them was tax: `gross_sales`, `sales_total` and `returns_total` are
all tax-inclusive, so whoever closed a shift could not check the day's VAT at all.

The rule: `figures["tax"]` equals the VAT on the shift's sales less the VAT on the shift's returns, read straight
from the rows - 200.00 + 14% is 28.00 of VAT, an exempt 100.00 carries none, and a returned taxable line hands its
14.00 back.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closetax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ShiftCloseTaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            taxed = Medicine(name_en="CT-TAX", name_ar="خاضع", barcode="CT1", purchase_price=50, selling_price=100,
                             min_stock=0, egs_tax_code="EG-200002-02")
            exm = Medicine(name_en="CT-EXM", name_ar="معفى", barcode="CT2", purchase_price=50, selling_price=100,
                           min_stock=0, egs_tax_code="EG-100001-01", tax_treatment="exempt",
                           tax_reason_code="vat_exempt_medicine")
            db.add_all([taxed, exm])
            db.flush()
            for med in (taxed, exm):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"CB{med.id}", quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=50,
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
        cls.h = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}

    def setUp(self):
        self.expected_tax = Decimal("0")
        self.shift = self.c.post("/api/shifts/open", headers=self.h,
                                 json={"branch_id": 1, "opening_cash": 0}).json()
        self.shift_id = (self.shift.get("shift") or self.shift)["id"]

    def tearDown(self):
        body = self.c.get("/api/shifts/current", headers=self.h).json()
        shift = body.get("shift") or body
        if shift.get("status") == "open":
            self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.h,
                        json={"counted_cash": float(shift["figures"]["expected_cash"])})

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).one()[0]
        finally:
            db.close()

    def _sell(self, items):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000.0, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        self.expected_tax += Decimal(str(r.json()["tax_amount"]))
        return r.json()

    def _close(self):
        body = self.c.get("/api/shifts/current", headers=self.h).json()
        shift = body.get("shift") or body
        r = self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.h,
                        json={"counted_cash": float(shift["figures"]["expected_cash"])})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _rows_tax(self):
        """The same figure read from the endpoints themselves: the VAT each sale charged less the VAT each return
        handed back. Two numbers, not one - the close has to match what the till already reported."""
        return self.expected_tax

    def test_a_taxed_sale_shows_its_vat_in_the_close(self):
        self._sell([{"medicine_id": self._med_id("CT-TAX"), "quantity": 2}])
        closed = self._close()
        figures = (closed.get("shift") or closed)["figures"]
        self.assertIn("tax", figures, msg=f"the close carries the VAT: {sorted(figures)}")
        self.assertAlmostEqual(float(figures["tax"]), 28.00, places=2, msg=f"{figures}")
        self.assertAlmostEqual(float(figures["tax"]), float(self._rows_tax()), places=2,
                               msg="the close figure and the rows it comes from must be the same number")

    def test_an_exempt_sale_adds_no_vat(self):
        self._sell([{"medicine_id": self._med_id("CT-EXM"), "quantity": 1}])
        closed = self._close()
        figures = (closed.get("shift") or closed)["figures"]
        self.assertAlmostEqual(float(figures["tax"]), 0.00, places=2, msg=f"{figures}")

    def test_a_returned_taxable_line_takes_its_vat_back_out(self):
        tax = self._med_id("CT-TAX")
        self._sell([{"medicine_id": tax, "quantity": 2}])
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": tax, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.expected_tax -= Decimal(str(r.json()["tax_amount"]))
        self.assertAlmostEqual(float(r.json()["tax_amount"]), 14.00, places=2, msg=f"{r.json()}")
        closed = self._close()
        figures = (closed.get("shift") or closed)["figures"]
        self.assertAlmostEqual(float(figures["tax"]), 14.00, places=2,
                               msg=f"28.00 charged less 14.00 handed back: {figures}")
        self.assertAlmostEqual(float(figures["tax"]), float(self._rows_tax()), places=2, msg=f"{figures}")

    def test_a_whole_refund_reverses_the_vat_because_the_goods_come_back(self):
        """The refund flow is a return under another name: it writes no SaleReturn row, but it puts the goods back on
        the shelf (`_put_sale_item_back` and a `refund` stock movement), so the VAT leaves with them (#2121)."""
        sale = self._sell([{"medicine_id": self._med_id("CT-TAX"), "quantity": 1}])
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2, msg=f"{sale}")
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h, json={"reason": "customer changed mind"})
        self.assertIn(r.status_code, (200, 201), r.text)
        self.expected_tax -= Decimal(str(sale["tax_amount"]))  # the sale came back whole
        closed = self._close()
        figures = (closed.get("shift") or closed)["figures"]
        self.assertAlmostEqual(float(figures["tax"]), 0.00, places=2,
                               msg=f"the goods are back and the VAT with them: {figures}")
        self.assertAlmostEqual(float(figures["tax"]), float(self._rows_tax()), places=2, msg=f"{figures}")

    def test_the_slip_prints_the_same_vat(self):
        self._sell([{"medicine_id": self._med_id("CT-TAX"), "quantity": 2}])
        closed = self._close()
        shift = closed.get("shift") or closed
        self.assertIn("tax", shift["slip"], msg=f"the printed slip shows it too: {sorted(shift['slip'])}")
        self.assertAlmostEqual(float(shift["slip"]["tax"]), float(shift["figures"]["tax"]), places=2,
                               msg=f"{shift['slip']} vs {shift['figures']}")
