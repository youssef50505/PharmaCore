"""Suppliers page lists (suppliers, payments, credit notes): query count does not grow with rows. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_supperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Supplier, SupplierCreditNote, SupplierPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N = 30


class SuppliersListPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).first()
            cls.sids = []
            for i in range(N):
                s = Supplier(name_en=f"PerfSup {i:03d}", name_ar="", payment_terms="Net 30")
                db.add(s)
                db.flush()
                cls.sids.append(s.id)
            cls.first = cls.sids[0]
            for k, (st, amt) in enumerate([("pending", 100), ("received", 250), ("cancelled", 999)]):
                db.add(PurchaseOrder(po_number=f"PERF-{k}", supplier_id=cls.first, branch_id=u.branch_id, status=st, total_amount=amt, paid_amount=0))
            db.flush()
            po = db.query(PurchaseOrder).filter(PurchaseOrder.po_number == "PERF-1").first()
            for i in range(12):
                db.add(SupplierPayment(supplier_id=cls.first, purchase_order_id=po.id if i % 2 else None, amount=1, payment_method="cash", paid_by=u.id))
                db.add(SupplierCreditNote(credit_number=f"PCN-{i}", supplier_id=cls.first, medicine_id=med.id, quantity=1, amount=1, applied_amount=0, reason="x"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _count(self, url):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(url, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), n["v"]

    def test_supplier_list_totals_exclude_cancelled_and_zero_po_suppliers_are_zero(self):
        rows, _ = self._count("/api/suppliers")
        r0 = next(r for r in rows if r["id"] == self.first)
        self.assertEqual((r0["po_count"], r0["total_purchased"]), (3, 350.0))
        other = next(r for r in rows if r["id"] == self.sids[1])
        self.assertEqual((other["po_count"], other["total_purchased"]), (0, 0.0))

    def test_supplier_list_query_count_is_flat(self):
        rows, n = self._count("/api/suppliers")
        self.assertGreaterEqual(len(rows), N)
        self.assertLessEqual(n, 8, n)  # auth + page check + suppliers + one grouped PO query

    def test_payments_and_credit_notes_query_count_is_flat(self):
        pays, n1 = self._count(f"/api/suppliers/{self.first}/payments")
        self.assertEqual(len(pays), 12)
        self.assertTrue(any(p["po_number"] == "PERF-1" for p in pays))
        self.assertTrue(all(p["paid_by_name"] for p in pays))
        self.assertLessEqual(n1, 8, n1)
        notes, n2 = self._count(f"/api/suppliers/{self.first}/credit-notes")
        self.assertEqual(len(notes), 12)
        self.assertTrue(all(x["medicine_name_en"] for x in notes))
        self.assertLessEqual(n2, 8, n2)


if __name__ == "__main__":
    unittest.main()
