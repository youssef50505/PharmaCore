"""Purchases and supplier credit notes in the ledger: received goods owe 2000 against 1200 stock,
supplier payments and credit notes clear the payable, and the sheet stays balanced."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, Medicine, PurchaseOrder, PurchaseOrderItem, StockMovement, Supplier,  # noqa: E402
                        SupplierCreditNote, SupplierPayment, User)  # noqa: E402
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LedgerPurchasesCreditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # isolate the scenario from seeded purchasing rows
            db.query(SupplierCreditNote).delete(); db.query(SupplierPayment).delete()
            db.query(PurchaseOrderItem).delete(); db.query(PurchaseOrder).delete()
            # The seeded receipts are stock movements with no order behind them, and they now book their own ledger
            # entries (#2078). This test is named for the purchase credit entries, so a fixture that kept the seeded
            # world would measure the seed instead of the behaviour it names; the seed itself is watched by
            # tests/test_inventory_reconciles_2078.py, which reconciles account 1200 to the batches.
            db.query(StockMovement).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            received = PurchaseOrder(po_number="AP-PO-1", supplier_id=sup.id, branch_id=br.id, status="received",
                                     order_date=date(2019, 5, 1), received_date=date(2019, 5, 10), created_by=admin.id)
            partial = PurchaseOrder(po_number="AP-PO-2", supplier_id=sup.id, branch_id=br.id, status="partial",
                                    order_date=date(2019, 5, 2), received_date=date(2019, 5, 11), created_by=admin.id)
            pending = PurchaseOrder(po_number="AP-PO-3", supplier_id=sup.id, branch_id=br.id, status="pending",
                                    order_date=date(2019, 5, 3), created_by=admin.id)
            june = PurchaseOrder(po_number="AP-PO-4", supplier_id=sup.id, branch_id=br.id, status="received",
                                 order_date=date(2019, 6, 1), received_date=date(2019, 6, 2), created_by=admin.id)
            db.add_all([received, partial, pending, june])
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=received.id, medicine_id=med.id, quantity_ordered=20,
                                     quantity_received=20, unit_cost=8))  # 160 owed
            db.add(PurchaseOrderItem(purchase_order_id=partial.id, medicine_id=med.id, quantity_ordered=30,
                                     quantity_received=10, unit_cost=5))  # only the 10 received count: 50
            db.add(PurchaseOrderItem(purchase_order_id=pending.id, medicine_id=med.id, quantity_ordered=5,
                                     quantity_received=0, unit_cost=9))
            db.add(PurchaseOrderItem(purchase_order_id=june.id, medicine_id=med.id, quantity_ordered=7,
                                     quantity_received=7, unit_cost=10))  # outside May
            db.add(SupplierPayment(supplier_id=sup.id, branch_id=br.id, amount=100, payment_method="cash",
                                   paid_at=datetime(2019, 5, 12, 12), paid_by=admin.id))
            db.add(SupplierCreditNote(credit_number="AP-CN-1", supplier_id=sup.id, amount=40, reason="expired stock",
                                      created_by=admin.id, created_at=datetime(2019, 5, 14, 9)))
            db.commit()
            cls.branch_id = br.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def entries(self, source):
        db = SessionLocal()
        try:
            return [e for e in journal(db, date(2019, 5, 1), date(2019, 5, 31)) if e["source"] == source]
        finally:
            db.close()

    def test_a_received_goods_debit_stock_and_credit_payables_at_received_value(self):
        by_memo = {e["memo"]: e for e in self.entries("purchases")}
        self.assertEqual(set(by_memo), {"Goods received AP-PO-1", "Goods received AP-PO-2"})  # pending and June stay out
        e1 = {a: (d, c) for a, d, c in by_memo["Goods received AP-PO-1"]["lines"]}
        self.assertEqual(e1["1200"], (160, 0))
        self.assertEqual(e1["2000"], (0, 160))
        e2 = {a: (d, c) for a, d, c in by_memo["Goods received AP-PO-2"]["lines"]}
        self.assertEqual(e2["1200"], (50, 0))  # received quantity only, never the ordered one
        self.assertEqual(e2["2000"], (0, 50))

    def test_b_payment_and_credit_note_clear_the_payable(self):
        pay = self.entries("supplier_payments")
        self.assertEqual(len(pay), 1)
        self.assertEqual({a: (d, c) for a, d, c in pay[0]["lines"]}, {"2000": (100, 0), "1000": (0, 100)})
        cn = self.entries("supplier_credit")
        self.assertEqual(len(cn), 1)
        self.assertEqual({a: (d, c) for a, d, c in cn[0]["lines"]}, {"2000": (40, 0), "1200": (0, 40)})

    def test_c_the_books_balance_and_the_sheet_shows_the_net_position(self):
        db = SessionLocal()
        try:
            tb = trial_balance(journal(db, date(2000, 1, 1), date(2019, 5, 31)))
            self.assertTrue(tb["balanced"])
        finally:
            db.close()
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-05-31", headers=self.h).json()
        assets = {a["code"]: a["amount"] for a in b["assets"]}
        liab = {a["code"]: a["amount"] for a in b["liabilities"]}
        self.assertAlmostEqual(assets["1200"], 160 + 50 - 40, places=2)
        self.assertAlmostEqual(liab["2000"], 160 + 50 - 100 - 40, places=2)
        self.assertTrue(b["balanced"])

    def test_d_branch_view_keeps_purchases_and_payments_but_not_credit_notes(self):
        db = SessionLocal()
        try:
            sources = {e["source"] for e in journal(db, date(2019, 5, 1), date(2019, 5, 31), branch_id=self.branch_id)}
        finally:
            db.close()
        self.assertIn("purchases", sources)
        self.assertIn("supplier_payments", sources)
        self.assertNotIn("supplier_credit", sources)  # credit notes carry no branch


if __name__ == "__main__":
    unittest.main()
