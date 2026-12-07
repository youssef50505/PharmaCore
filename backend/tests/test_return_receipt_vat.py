"""A return voucher and its JSON must state the VAT the return gave back, not only the gross refund.

The ledger already reverses the tax: a refund pays back part of a taxed bill, and the tax inside it is the sale's
tax pro-rated to the share of the bill that came back. The return JSON and the printed voucher carried only the
gross refund, so a pharmacy handing a customer a return receipt could not show the 14.00 of VAT inside a 114.00
refund, and the tax report could not be tied back to a piece of paper (#1767).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_vat_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'returnvat.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import _return_receipt_rows  # noqa: E402


class ReturnReceiptVatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the taxable subject of this file: a medicine is exempt by default now, so this one is marked taxable
            med = Medicine(name_en="VAT Med", name_ar="دواء الضريبة", barcode="RVAT-1", purchase_price=60.0,
                           selling_price=100.0, min_stock=0, tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RV1", quantity=50, purchase_price=60.0,
                                 selling_price=100.0, expiry_date=clock.today() + timedelta(days=300), status="active"))
            # a tax-free sale is an exempt item now, not a shop with a zero rate: the rate is a setting a shop has to
            # record, and exemption belongs to the medicine
            exempt = Medicine(name_en="EXEMPT Med", name_ar="دواء معفى", barcode="RVAT-2", purchase_price=60.0,
                              selling_price=100.0, min_stock=0, tax_treatment="exempt",
                              tax_reason_code="vat_exempt_medicine")
            db.add(exempt)
            db.flush()
            db.add(MedicineBatch(medicine_id=exempt.id, branch_id=1, batch_number="RV2", quantity=50,
                                 purchase_price=60.0, selling_price=100.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med = med.id
            cls.exempt = exempt.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        cls.set_tax(14)

    @classmethod
    def tearDownClass(cls):
        cls.set_tax(0)
        engine.dispose()

    @classmethod
    def set_tax(cls, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def sale_exempt(self, qty):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.exempt, "quantity": qty}], "payment_method": "cash",
            "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sale(self, qty, discount=0):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.med, "quantity": qty}], "payment_method": "cash",
            "amount_paid": 100000, "discount_amount": discount})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_114_refund_states_100_net_and_14_vat(self):
        # two boxes at 100.00: subtotal 200.00, tax 28.00, total 228.00; one box back is half the bill
        sale = self.sale(2)
        self.assertAlmostEqual(sale["tax_amount"], 28.00, places=2)
        self.assertAlmostEqual(sale["total_amount"], 228.00, places=2)
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(ret.status_code, 200, ret.text)
        body = ret.json()
        # hand-computed: half of 228.00 is 114.00; half of the 28.00 tax is 14.00, so the net is 100.00
        self.assertAlmostEqual(body["refund_amount"], 114.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 14.00, places=2)
        self.assertAlmostEqual(body["net_amount"], 100.00, places=2)
        self.assertAlmostEqual(body["net_amount"] + body["tax_amount"], body["refund_amount"], places=2)

    def test_the_voucher_prints_the_net_and_the_vat_above_the_refund_total(self):
        sale = self.sale(2)
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(ret.status_code, 200, ret.text)
        db = SessionLocal()
        try:
            from app.models import SaleReturn
            row = db.query(SaleReturn).filter(SaleReturn.id == ret.json()["id"]).one()
            labels = {r[4]: r[5] for r in _return_receipt_rows(row) if len(r) == 6}
        finally:
            db.close()
        self.assertEqual(labels.get("Net"), "100.00")
        self.assertEqual(labels.get("VAT"), "14.00")
        self.assertEqual(labels.get("Refund total"), "114.00 EGP")

    def test_a_discounted_taxed_return_states_its_own_share_of_the_tax(self):
        # three boxes at 100.00 less a 30.00 discount: 270.00 net + 14% = 307.80, tax 37.80; a third back
        sale = self.sale(3, discount=30)
        self.assertAlmostEqual(sale["total_amount"], 307.80, places=2)
        self.assertAlmostEqual(sale["tax_amount"], 37.80, places=2)
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(ret.status_code, 200, ret.text)
        body = ret.json()
        # hand-computed: a third of 307.80 is 102.60 and a third of the 37.80 tax is 12.60, leaving 90.00 net
        self.assertAlmostEqual(body["refund_amount"], 102.60, places=2)
        self.assertAlmostEqual(body["tax_amount"], 12.60, places=2)
        self.assertAlmostEqual(body["net_amount"], 90.00, places=2)

    def test_an_exempt_return_has_no_vat_figure(self):
        # moved from "the shop's rate is zero" to "the item is exempt": once a shop has to record its rate, a zero
        # rate is no longer how a tax-free sale is said, and an exempt line still sells whatever the rate is
        try:
            sale = self.sale_exempt(1)
            self.assertAlmostEqual(sale["tax_amount"], 0.0, places=2)
            ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                              json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
            self.assertEqual(ret.status_code, 200, ret.text)
            body = ret.json()
            self.assertAlmostEqual(body["refund_amount"], 100.00, places=2)
            self.assertAlmostEqual(body["tax_amount"], 0.0, places=2)
            self.assertAlmostEqual(body["net_amount"], 100.00, places=2)
            db = SessionLocal()
            try:
                from app.models import SaleReturn
                row = db.query(SaleReturn).filter(SaleReturn.id == body["id"]).one()
                labels = [r[4] for r in _return_receipt_rows(row) if len(r) == 6]
            finally:
                db.close()
            self.assertNotIn("VAT", labels)  # nothing to declare: the voucher does not print a 0.00 tax line
        finally:
            self.set_tax(14)


if __name__ == "__main__":
    unittest.main()
