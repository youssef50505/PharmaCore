"""Input VAT on purchases (issue 242): the owner-entered tax on a purchase order is a 2100 debit in the
ledger (capped at the received value), the payable stays gross, and the VAT report nets it as
net_vat_payable while net_tax_due stays output-only. Orders without tax book exactly like before."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inpvat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'iv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, PurchaseOrder, PurchaseOrderItem, Supplier, SupplierPayment, User  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InputVatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SupplierPayment).delete()
            db.query(PurchaseOrderItem).delete(); db.query(PurchaseOrder).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            cls.ids = {}
            specs = [
                ("IV-PO-1", "received", date(2019, 5, 10), 20, 20, 8, 16),   # 160 owed, 16 input VAT
                ("IV-PO-2", "received", date(2019, 5, 11), 30, 10, 5, 80),   # 10 of 30 received: a third of the 80 tax lands
                ("IV-PO-3", "received", date(2019, 5, 12), 5, 5, 9, None),   # no tax: exactly like before
                ("IV-PO-4", "received", date(2019, 6, 2), 7, 7, 10, 14),     # June: outside the May report
                ("IV-PO-5", "pending", date(2019, 5, 3), 5, 0, 9, 9),        # not received: nothing booked
            ]
            for no, st, rday, qo, qr, cost, tax in specs:
                po = PurchaseOrder(po_number=no, supplier_id=sup.id, branch_id=br.id, status=st,
                                   order_date=date(2019, 5, 1), received_date=rday if st != "pending" else None,
                                   tax_amount=tax, created_by=admin.id)
                db.add(po); db.flush()
                db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=med.id, quantity_ordered=qo,
                                         quantity_received=qr, unit_cost=cost))
                cls.ids[no] = po.id
            db.commit()
            cls.branch_id = br.id
            cls.med_id = med.id
            cls.sup_id = sup.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _purchases(self):
        db = SessionLocal()
        try:
            return {e["memo"]: e for e in journal(db, date(2019, 5, 1), date(2019, 5, 31)) if e["source"] == "purchases"}
        finally:
            db.close()

    def test_ledger_books_input_vat_as_a_2100_debit_and_the_payable_is_gross(self):
        # unit costs are net of the invoice VAT: inventory at the received value, payable = value + tax
        e = self._purchases()["Goods received IV-PO-1"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"1200": (160.0, 0.0), "2100": (16.0, 0.0), "2000": (0.0, 176.0)})

    def test_tax_follows_the_goods_that_arrived(self):
        # 10 of 30 boxes received: a third of the 80 of tax (26.67) is input VAT, not the whole invoice's (#1878)
        e = self._purchases()["Goods received IV-PO-2"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"1200": (50.0, 0.0), "2100": (26.67, 0.0), "2000": (0.0, 76.67)})

    def test_order_without_tax_books_exactly_like_before(self):
        e = self._purchases()["Goods received IV-PO-3"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"1200": (45.0, 0.0), "2000": (0.0, 45.0)})
        self.assertNotIn("IV-PO-5", " ".join(self._purchases()))  # pending: nothing booked

    def test_vat_report_nets_input_vat_and_keeps_net_tax_due_output_only(self):
        r = self.c.get("/api/reports/vat?month=2019-05", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        v = r.json()
        self.assertEqual(v["input_vat"], 42.67)  # 16 + 26.67 (a third of 80); June's 14 is outside
        self.assertTrue(v["input_vat_recorded"])
        self.assertEqual(v["net_tax_due"], 0.0)  # no May sales in this database: unchanged, output-only
        self.assertEqual(v["net_vat_payable"], -42.67)
        r = self.c.get("/api/reports/vat?month=2019-04", headers=self.h)
        v = r.json()
        # a month with no purchase order recorded sends no input VAT at all, not a zero: `null` is the unentered
        # figure, and the net payable is unchanged by it (#2281)
        # the payable is unstated too, for the same reason: nothing was netted against a figure nobody entered
        self.assertEqual((v["input_vat"], v["input_vat_recorded"], v["net_vat_payable"]), (None, False, None))
        self.assertEqual(v["input_vat_zero_reason"], "not_recorded")

    def test_receive_adds_the_tax_to_the_supplier_balance_on_the_first_receipt(self):
        db = SessionLocal()
        try:
            sup = db.query(Supplier).order_by(Supplier.id).first()
            before = float(sup.balance_due or 0)
        finally:
            db.close()
        po = self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": sup.id, "branch_id": self.branch_id, "tax_amount": 14,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 10, "unit_cost": 10}]}).json()
        items = self.c.get(f"/api/purchases?limit=200", headers=self.h).json()
        po_row = next(x for x in items if x["id"] == po["id"])
        item_id = po_row["items"][0]["id"]
        r = self.c.post(f"/api/purchases/{po['id']}/receive", headers=self.h, json={
            "items": [{"item_id": item_id, "quantity_received": 10, "batch_number": "VATT1", "expiry_date": "2030-01-01"}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            sup = db.query(Supplier).order_by(Supplier.id).first()
            self.assertEqual(round(float(sup.balance_due) - before, 2), 114.0)  # 100 goods + 14 tax
        finally:
            db.close()

    def test_create_validates_tax_against_the_total(self):
        med = self.med_id
        ok = self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.sup_id, "branch_id": self.branch_id, "tax_amount": 14,
            "items": [{"medicine_id": med, "quantity_ordered": 10, "unit_cost": 10}]})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["total_amount"], 100.0)
        po = self.c.get(f"/api/purchases/{ok.json()['id']}", headers=self.h)
        if po.status_code == 200:
            self.assertEqual(po.json().get("tax_amount"), 14.0)
        bad = self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.sup_id, "branch_id": self.branch_id, "tax_amount": 140,
            "items": [{"medicine_id": med, "quantity_ordered": 10, "unit_cost": 10}]})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("po_tax_exceeds_total", bad.text)


    def test_payment_against_a_taxed_po_can_cover_the_tax_too(self):
        # the PO owes value + tax after receipt: a payment against it must accept the full gross,
        # not cap at the net received value and force the tax into a separate on-account payment
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            sup = db.get(Supplier, self.sup_id)
            po = PurchaseOrder(po_number="IV-PO-PAY", supplier_id=sup.id, branch_id=self.branch_id,
                               status="received", order_date=date(2019, 3, 1), received_date=date(2019, 3, 10),
                               tax_amount=10, created_by=admin.id)
            db.add(po); db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=self.med_id,
                                     quantity_ordered=10, quantity_received=10, unit_cost=10))
            sup.balance_due = 110.0
            db.commit()
            po_id = po.id
        finally:
            db.close()
        r = self.c.post("/api/suppliers/payments", headers=self.h,
                        json={"supplier_id": self.sup_id, "purchase_order_id": po_id,
                              "amount": 110, "payment_method": "bank_transfer"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(PurchaseOrder, po_id).paid_amount, 110.0)
            self.assertEqual(db.get(Supplier, self.sup_id).balance_due, 0.0)
        finally:
            db.close()

    def test_payables_aging_buckets_the_tax_with_its_po(self):
        # the VAT is owed with the goods, so an overdue taxed PO ages the tax into the PO's bucket,
        # not into "current" as unallocatable balance
        from app.modules.purchasing.purchases_service import compute_payables_aging
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            sup = Supplier(name_en="IV Aging Sup", name_ar="مورد ضريبة", payment_terms="Net 30", balance_due=176.0)
            db.add(sup); db.flush()
            po = PurchaseOrder(po_number="IV-PO-AGING", supplier_id=sup.id, branch_id=self.branch_id,
                               status="received", order_date=date(2019, 3, 1), received_date=date(2019, 3, 10),
                               tax_amount=16, created_by=admin.id)
            db.add(po); db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=self.med_id,
                                     quantity_ordered=20, quantity_received=20, unit_cost=8))
            db.commit()
            sup_id = sup.id
            entry = next(e for e in compute_payables_aging(db) if e["supplier_id"] == sup_id)
            self.assertEqual(entry["buckets"]["90+"], 176.0)
            self.assertEqual(entry["buckets"]["current"], 0.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
