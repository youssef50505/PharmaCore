"""Objects reached by id (path parameter or body id) must stay inside the caller's branch.

The router-level branch_scope guard only sees branch_id in the query string or JSON body, so
endpoints that take a sale, batch or similar id have to check the owning branch themselves
(security.in_own_branch). Covered here: sale receipt PDF, stocktake, expired-batch disposal.
Also checks the role gates and the money/audit side effects of those writes. Isolated DB.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_objbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ob.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import now as clock_now, today as clock_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Expense, Medicine, MedicineBatch, Sale, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

from datetime import timedelta  # noqa: E402


class ObjectBranchAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.a, cls.b = branches[0].id, branches[1].id
            db.query(User).filter(User.username == "pharmacist").first().branch_id = cls.a
            db.query(User).filter(User.username == "cashier").first().branch_id = cls.a
            admin = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).first()
            # the stock ledger counts tablets, a batch counts boxes: the seeded medicine's own pack says how many
            cls.pack = max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)
            db.add(Sale(invoice_number="INV-OB-B", branch_id=cls.b, cashier_id=admin.id, subtotal=50, total_amount=50,
                        amount_paid=50, payment_method="cash", status="completed", created_at=clock_now()))
            db.add(Sale(invoice_number="INV-OB-A", branch_id=cls.a, cashier_id=admin.id, subtotal=50, total_amount=50,
                        amount_paid=50, payment_method="cash", status="completed", created_at=clock_now()))
            exp = clock_today() - timedelta(days=5)
            cls.batches = {}
            for tag, br in (("a", cls.a), ("b", cls.b)):
                for kind in ("stock", "dispose"):
                    bt = MedicineBatch(medicine_id=med.id, branch_id=br, batch_number=f"OB-{tag}-{kind}", quantity=10,
                                       purchase_price=12.5, selling_price=20, expiry_date=exp, status="active")
                    db.add(bt)
                    db.flush()
                    cls.batches[(tag, kind)] = bt.id
            db.commit()
            cls.sale_a = db.query(Sale).filter(Sale.invoice_number == "INV-OB-A").first().id
            cls.sale_b = db.query(Sale).filter(Sale.invoice_number == "INV-OB-B").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
                                      "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def qty(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().quantity
        finally:
            db.close()

    # --- receipt PDF -------------------------------------------------------
    def test_receipt_pdf_own_branch_ok_other_branch_denied(self):
        ok = self.c.get(f"/api/sales/{self.sale_a}/receipt/pdf", headers=self.h["cashier"])
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertTrue(ok.content.startswith(b"%PDF"))
        other = self.c.get(f"/api/sales/{self.sale_b}/receipt/pdf", headers=self.h["cashier"])
        self.assertIn(other.status_code, (403, 404), "a cashier must not read another branch's receipt")

    def test_receipt_pdf_owner_reaches_every_branch_and_anonymous_is_refused(self):
        self.assertEqual(self.c.get(f"/api/sales/{self.sale_b}/receipt/pdf", headers=self.h["admin"]).status_code, 200)
        self.assertIn(self.c.get(f"/api/sales/{self.sale_a}/receipt/pdf").status_code, (401, 403))

    # --- stocktake ---------------------------------------------------------
    def test_stocktake_role_gate_and_validation(self):
        bid = self.batches[("a", "stock")]
        body = [{"batch_id": bid, "physical_quantity": 7}]
        self.assertEqual(self.c.post("/api/inventory/stocktake", json=body, headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.qty(bid), 10)
        neg = self.c.post("/api/inventory/stocktake", json=[{"batch_id": bid, "physical_quantity": -1}], headers=self.h["pharmacist"])
        self.assertEqual(neg.status_code, 422)
        self.assertEqual(self.qty(bid), 10)

    def test_stocktake_own_branch_records_variance_movement_and_audit(self):
        bid = self.batches[("a", "stock")]
        r = self.c.post("/api/inventory/stocktake", headers=self.h["pharmacist"],
                        json=[{"batch_id": bid, "physical_quantity": 7, "reason": "count"},
                              {"batch_id": bid, "physical_quantity": 7}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(bid), 7)
        db = SessionLocal()
        try:
            moves = db.query(StockMovement).filter(StockMovement.batch_id == bid, StockMovement.movement_type == "stocktake").all()
            self.assertEqual([m.quantity_change for m in moves], [-3 * self.pack],
                             "second identical line is a no-op (the ledger counts tablets)")
            self.assertTrue(db.query(AuditLog).filter(AuditLog.action == "STOCKTAKE_APPLIED").count() >= 1)
        finally:
            db.close()
        self.c.post("/api/inventory/stocktake", json=[{"batch_id": bid, "physical_quantity": 10}], headers=self.h["pharmacist"])

    def test_stocktake_cannot_change_another_branch(self):
        bid = self.batches[("b", "stock")]
        r = self.c.post("/api/inventory/stocktake", json=[{"batch_id": bid, "physical_quantity": 1}], headers=self.h["pharmacist"])
        self.assertEqual(self.qty(bid), 10, f"pharmacist of branch A changed branch B stock (status {r.status_code})")
        r = self.c.post("/api/inventory/stocktake", json=[{"batch_id": bid, "physical_quantity": 4}], headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.qty(bid), 4)
        self.c.post("/api/inventory/stocktake", json=[{"batch_id": bid, "physical_quantity": 10}], headers=self.h["admin"])

    def test_stocktake_with_a_foreign_line_applies_nothing(self):
        mine, theirs = self.batches[("a", "stock")], self.batches[("b", "stock")]
        r = self.c.post("/api/inventory/stocktake", headers=self.h["pharmacist"],
                        json=[{"batch_id": mine, "physical_quantity": 2}, {"batch_id": theirs, "physical_quantity": 2}])
        self.assertEqual(r.status_code, 403)
        self.assertEqual((self.qty(mine), self.qty(theirs)), (10, 10), "all or nothing")

    # --- expired batch disposal -------------------------------------------
    def test_dispose_role_gate_zero_stock_and_money(self):
        bid = self.batches[("a", "dispose")]
        url = f"/api/expirations/{bid}/action?action=dispose&reason=expired"
        self.assertEqual(self.c.post(url, headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.qty(bid), 10)
        bad = self.c.post(f"/api/expirations/{bid}/action?action=burn", headers=self.h["pharmacist"])
        self.assertEqual(bad.status_code, 422)
        db = SessionLocal()
        try:
            before = db.query(Expense).filter(Expense.category == "damage_loss").count()
        finally:
            db.close()
        ok = self.c.post(url, headers=self.h["pharmacist"])
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.qty(bid), 0)
        db = SessionLocal()
        try:
            exps = db.query(Expense).filter(Expense.category == "damage_loss").all()
            self.assertEqual(len(exps), before + 1)
            self.assertEqual(round(float(exps[-1].amount), 2), 125.00)  # 10 units x 12.50
            moves = db.query(StockMovement).filter(StockMovement.batch_id == bid, StockMovement.movement_type == "disposal").all()
            self.assertEqual([m.quantity_change for m in moves], [-10 * self.pack])
        finally:
            db.close()
        again = self.c.post(url, headers=self.h["pharmacist"])
        self.assertEqual(again.status_code, 400, "disposing an empty batch twice must not book a second loss")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).filter(Expense.category == "damage_loss").count(), before + 1)
        finally:
            db.close()

    def test_dispose_cannot_touch_another_branch(self):
        bid = self.batches[("b", "dispose")]
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["pharmacist"])
        self.assertEqual(self.qty(bid), 10, f"pharmacist of branch A disposed branch B stock (status {r.status_code})")


if __name__ == "__main__":
    unittest.main()
