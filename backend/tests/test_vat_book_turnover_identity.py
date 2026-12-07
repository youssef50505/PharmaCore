"""The treatment book's turnover is the base it is built from: sales net less refunds net, per treatment (#2121).

A guard, not a fix: it reads the same month two ways - the endpoint's `turnover` per bucket, and the rows the till
wrote (each sale line's net, each return's net taken from the return the API returned) - and requires the same number
in each bucket. A return leaves the bucket it was sold under, whether it came in with its invoice or without it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatbook_identity_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vbi.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import selectinload  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.shared.values import line_net_after_discount  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BUCKETS = {"shop": "taxable_turnover", "exempt": "exempt_turnover", "zero": "zero_rated_turnover"}


class VatBookTurnoverIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # Declared, not defaulted: the catalogue default is exempt, and this row is the taxable side.
            shop = Medicine(name_en="VBI-SHOP", name_ar="خاضع", barcode="VBI1", purchase_price=50, selling_price=100,
                            min_stock=0, egs_tax_code="EG-200002-02",
                            tax_treatment="shop", tax_reason_code="shop_default")
            exempt = Medicine(name_en="VBI-EXEMPT", name_ar="معفى", barcode="VBI2", purchase_price=50,
                              selling_price=100, min_stock=0, egs_tax_code="EG-100001-01", tax_treatment="exempt",
                              tax_reason_code="vat_exempt_medicine")
            zero = Medicine(name_en="VBI-ZERO", name_ar="صفر", barcode="VBI3", purchase_price=50, selling_price=100,
                            min_stock=0, egs_tax_code="EG-200001-01", tax_treatment="zero",
                            tax_reason_code="vat_zero_export")
            db.add_all([shop, exempt, zero])
            db.flush()
            for med in (shop, exempt, zero):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"VB{med.id}", quantity=50,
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
        cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})

    def _med(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.name_en == name_en).one()
        finally:
            db.close()

    def _turnover(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={month}-01&date_to={clock.today().isoformat()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _line_id(self, sale_id, medicine_id):
        db = SessionLocal()
        try:
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id,
                                                SaleItem.medicine_id == medicine_id).one()[0]
        finally:
            db.close()

    def _rows_net_by_bucket(self, medicine_ids):
        """The book's base for the medicines this test sold, read from the rows: sale lines' net after the invoice's
        own discount, per treatment. Everything else in the database (the demo seed included) is left out, and the
        test compares the book's delta instead of its absolute total for the same reason."""
        db = SessionLocal()
        try:
            out = {b: Decimal("0") for b in BUCKETS}
            for sale in db.query(Sale).options(selectinload(Sale.items)).filter(
                    Sale.status == "completed", Sale.branch_id == 1).all():
                nets = line_net_after_discount(sale)
                for item in sale.items:
                    if item.medicine_id not in medicine_ids:
                        continue
                    net = nets.get(item.id)
                    if net is None:
                        continue
                    bucket = item.tax_treatment if item.tax_treatment in out else "shop"
                    out[bucket] += Decimal(str(net))
            return out
        finally:
            db.close()

    def test_the_book_turnover_is_sales_net_less_refunds_net_per_treatment(self):
        self.before = self._turnover()
        shop, exempt, zero = self._med("VBI-SHOP"), self._med("VBI-EXEMPT"), self._med("VBI-ZERO")
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500.0,
            "items": [{"medicine_id": shop.id, "quantity": 1}, {"medicine_id": exempt.id, "quantity": 1},
                      {"medicine_id": zero.id, "quantity": 1}]}).json()
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2, msg=f"{sale}")

        # one return with its invoice, one without: both must leave the bucket they were sold under
        linked = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                             json={"items": [{"sale_item_id": self._line_id(sale["id"], shop.id), "quantity": 1}]})
        self.assertEqual(linked.status_code, 200, linked.text)
        unlinked = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "items": [{"medicine_id": exempt.id, "quantity": 1}]})
        self.assertEqual(unlinked.status_code, 200, unlinked.text)

        after = self._turnover()
        sold = self._rows_net_by_bucket({shop.id, exempt.id, zero.id})
        refunded = {"shop": Decimal("0"), "exempt": Decimal("0"), "zero": Decimal("0")}
        for ret, bucket in ((linked.json(), "shop"), (unlinked.json(), "exempt")):
            refunded[bucket] += (Decimal(str(ret["refund_amount"])) - Decimal(str(ret["tax_amount"])))
        for bucket, key in BUCKETS.items():
            expected = sold[bucket] - refunded[bucket]
            moved = Decimal(str(after[key])) - Decimal(str(self.before[key]))
            self.assertAlmostEqual(float(moved), float(expected), places=2,
                                   msg=f"{bucket}: the book moved {moved} and the rows moved {expected}")
        self.assertAlmostEqual(float(Decimal(str(after["taxable_turnover"])) - Decimal(str(self.before["taxable_turnover"]))),
                               0.00, places=2, msg=f"{after}")
        self.assertAlmostEqual(float(Decimal(str(after["zero_rated_turnover"])) - Decimal(str(self.before["zero_rated_turnover"]))),
                               100.00, places=2, msg=f"{after}")

    def test_a_whole_refund_leaves_the_book_like_it_leaves_the_close(self):
        """A sale refunded whole through the refund flow puts the goods back on the shelf, so its turnover and its
        VAT leave the book - the same rule the shift close follows (#2121)."""
        shop = self._med("VBI-SHOP")
        before = self._turnover()
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500.0,
            "items": [{"medicine_id": shop.id, "quantity": 1}]}).json()
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2, msg=f"{sale}")
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h, json={"reason": "whole refund"})
        self.assertIn(r.status_code, (200, 201), r.text)
        after = self._turnover()
        moved = Decimal(str(after["taxable_turnover"])) - Decimal(str(before["taxable_turnover"]))
        self.assertAlmostEqual(float(moved), 0.00, places=2,
                               msg=f"the goods came back, so the turnover goes with them: {after}")
        moved_vat = Decimal(str(after["output_vat"])) - Decimal(str(before["output_vat"]))
        self.assertAlmostEqual(float(moved_vat), 0.00, places=2,
                               msg=f"and the VAT on it goes with them: {after}")
