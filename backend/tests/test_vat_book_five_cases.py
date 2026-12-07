"""The five return shapes the tax book must get right, each on its own invoice (#2005, #2074).

One invoice per case: 2 boxes of a 100.00 taxable medicine (14% -> 28.00 of VAT) and 1 box of a 100.00 exempt
medicine. Whatever route the return comes in by, the base it leaves is the base it was sold under:

    case                      taxable base   exempt base
    standalone_exempt             200.00         0.00
    linked_exempt                 200.00         0.00
    linked_taxable                  0.00       100.00
    linked_partial_taxable        100.00       100.00
    standalone_after_close        200.00       100.00   (the return is refused: no drawer is open)

The invoice-less return used to be skipped by the treatment book entirely, so its exempt line stayed in the exempt
base the shop no longer had; and the line it names can belong to another invoice, so the treatment is read from the
line only when that line is the same medicine. QC's baseline on 2d97a3d0: standalone_exempt printed 100.00 / 100.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vat5_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'v5.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class VatBookFiveCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            for i in range(1, 7):
                # The taxable side of the book, declared: the catalogue default is exempt, and a drill that
                # measures taxable turnover writes the treatment instead of leaning on a default.
                tax = Medicine(name_en=f"V5-{i}-TAX", name_ar=f"خاضع {i}", barcode=f"V5T{i}",
                               purchase_price=50, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                               tax_treatment="shop", tax_reason_code="shop_default")
                exm = Medicine(name_en=f"V5-{i}-EXM", name_ar=f"معفى {i}", barcode=f"V5E{i}",
                               purchase_price=50, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                               tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
                db.add_all([tax, exm])
                db.flush()
                for med in (tax, exm):
                    db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"V5B{med.id}",
                                         quantity=50, loose_units=0, initial_quantity=50, purchase_price=50,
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
        cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})

    # helpers ---------------------------------------------------------------

    def _med(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.name_en == name_en).one()
        finally:
            db.close()

    def _book(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={month}-01&date_to={clock.today().isoformat()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _sell(self, i):
        tax, exm = self._med(f"V5-{i}-TAX"), self._med(f"V5-{i}-EXM")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 328.0,
            "items": [{"medicine_id": tax.id, "quantity": 2}, {"medicine_id": exm.id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(float(sale["tax_amount"]), 28.00, places=2, msg=f"{sale}")
        return sale

    def _line(self, sale, medicine_id):
        db = SessionLocal()
        try:
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale["id"],
                                                SaleItem.medicine_id == medicine_id).one()[0]
        finally:
            db.close()

    def _delta(self, before, after, key):
        return float(after[key]) - float(before[key])

    def _assert_base(self, before, after, taxable, exempt):
        self.assertAlmostEqual(self._delta(before, after, "taxable_turnover"), taxable, places=2,
                               msg=f"the taxable base is {taxable} after this return: {after}")
        self.assertAlmostEqual(self._delta(before, after, "exempt_turnover"), exempt, places=2,
                               msg=f"the exempt base is {exempt} after this return: {after}")

    # the five cases --------------------------------------------------------

    def test_standalone_exempt(self):
        """An exempt box comes back with no invoice: the taxable base keeps its 200.00, the exempt base empties."""
        before = self._book()
        sale = self._sell(1)
        exm = self._med("V5-1-EXM")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": exm.id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json().get("sale_id"), msg=f"a till return names no invoice: {r.json()}")
        self._assert_base(before, self._book(), 200.00, 0.00)

    def test_linked_exempt(self):
        before = self._book()
        sale = self._sell(2)
        exm = self._med("V5-2-EXM")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": self._line(sale, exm.id), "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self._assert_base(before, self._book(), 200.00, 0.00)

    def test_linked_taxable(self):
        before = self._book()
        sale = self._sell(3)
        tax = self._med("V5-3-TAX")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": self._line(sale, tax.id), "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["tax_amount"]), 28.00, places=2, msg=f"{r.json()}")
        self._assert_base(before, self._book(), 0.00, 100.00)

    def test_linked_partial_taxable(self):
        before = self._book()
        sale = self._sell(4)
        tax = self._med("V5-4-TAX")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": self._line(sale, tax.id), "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["tax_amount"]), 14.00, places=2, msg=f"{r.json()}")
        self._assert_base(before, self._book(), 100.00, 100.00)


    def test_standalone_full_return_after_a_partial_one(self):
        """The allowance is the money the refund hands back, tax inside it: the taxed line of a 100.00 + 100.00
        mixed bill is 114.00 gross, and a return of it after the exempt line came back must not be refused as
        114.00 against a 107.00 net share (#2074)."""
        sale = self._sell(6) if False else None
        tax, exm = self._med("V5-6-TAX"), self._med("V5-6-EXM")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 214.0,
            "items": [{"medicine_id": tax.id, "quantity": 1}, {"medicine_id": exm.id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["tax_amount"]), 14.00, places=2, msg=f"{r.json()}")
        first = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": exm.id, "quantity": 1}]})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": tax.id, "quantity": 1}]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertAlmostEqual(float(second.json()["refund_amount"]), 114.00, places=2,
                               msg=f"the taxed line hands back its gross: {second.json()}")
        self.assertAlmostEqual(float(second.json()["tax_amount"]), 14.00, places=2, msg=f"{second.json()}")

    def test_z_standalone_after_close(self):
        # named to run last: it closes the drawer, and every other case needs it open
        """The shift is closed, so no cash leaves a drawer: the return is refused and both bases stand."""
        before = self._book()
        sale = self._sell(5)
        shift = self.c.get("/api/shifts/current", headers=self.h).json()
        shift_id = (shift.get("shift") or shift)["id"]
        expected = float((shift.get("shift") or shift)["figures"]["expected_cash"])
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h,
                                     json={"counted_cash": expected}).status_code, 200)
        exm = self._med("V5-5-EXM")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": exm.id, "quantity": 1}]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_required", r.text)
        self._assert_base(before, self._book(), 200.00, 100.00)
