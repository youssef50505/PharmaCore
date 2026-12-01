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
                ("IV-PO-2", "received", date(2019, 5, 11), 30, 10, 5, 80),   # 50 received: tax capped at 50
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

    def test_ledger_books_input_vat_as_a_2100_debit_and_payable_stays_gross(self):
        e = self._purchases()["Goods received IV-PO-1"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"1200": (144.0, 0.0), "2100": (16.0, 0.0), "2000": (0.0, 160.0)})

    def test_tax_is_capped_at_the_received_value(self):
        e = self._purchases()["Goods received IV-PO-2"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"2100": (50.0, 0.0), "2000": (0.0, 50.0)})  # 1200 line is zero and drops out

    def test_order_without_tax_books_exactly_like_before(self):
        e = self._purchases()["Goods received IV-PO-3"]
        self.assertEqual({a: (float(d), float(c)) for a, d, c in e["lines"]},
                         {"1200": (45.0, 0.0), "2000": (0.0, 45.0)})
        self.assertNotIn("IV-PO-5", " ".join(self._purchases()))  # pending: nothing booked

    def test_vat_report_nets_input_vat_and_keeps_net_tax_due_output_only(self):
        r = self.c.get("/api/reports/vat?month=2019-05", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        v = r.json()
        self.assertEqual(v["input_vat"], 66.0)  # 16 + the capped 50; June's 14 is outside
        self.assertTrue(v["input_vat_recorded"])
        self.assertEqual(v["net_tax_due"], 0.0)  # no May sales in this database: unchanged, output-only
        self.assertEqual(v["net_vat_payable"], -66.0)
        r = self.c.get("/api/reports/vat?month=2019-04", headers=self.h)
        v = r.json()
        self.assertEqual((v["input_vat"], v["input_vat_recorded"], v["net_vat_payable"]), (0.0, False, 0.0))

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


if __name__ == "__main__":
    unittest.main()
