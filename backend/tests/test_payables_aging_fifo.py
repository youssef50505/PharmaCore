"""Payables aging allocation rules: on-account payments settle the oldest open PO first (FIFO),
a PO-linked payment clears only that PO, and the overdue bucket boundaries are exact.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_agingfifo_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'agingfifo.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import clock  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=365)).isoformat()


class PayablesAgingFifoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_id = db.query(Medicine.id).first()[0]
            cls.branch_id = db.query(MedicineBatch.branch_id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    def mk_supplier(self):
        # class-level counter: `self.n += 1` would shadow it on the instance and every test would reuse
        # "Aging Supplier 1" (the duplicate-name guard refuses that)
        type(self).n += 1
        r = self.call("POST", "/api/suppliers", {"name_en": f"Aging Supplier {type(self).__name__} {type(self).n}",
                                                 "name_ar": f"مورد {type(self).__name__} {type(self).n}"})
        assert r.status_code == 200, r.text
        return r.json()["id"]  # seeded default payment terms: Net 30

    def mk_po(self, supplier_id, qty=10, cost=25.0):
        r = self.call("POST", "/api/purchases",
                      {"supplier_id": supplier_id, "branch_id": self.branch_id,
                       "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def receive(self, po_id, qty):
        r = self.call("GET", "/api/purchases")
        item_id = next(p for p in r.json() if p["id"] == po_id)["items"][0]["id"]
        r = self.call("POST", f"/api/purchases/{po_id}/receive",
                      {"items": [{"item_id": item_id, "quantity_received": qty,
                                  "batch_number": f"BF{po_id}", "expiry_date": EXPIRY}]})
        assert r.status_code == 200, r.text

    def age_po(self, po_id, days):
        """Push the PO's receipt into the past so its due date lands where the test needs it."""
        db = SessionLocal()
        try:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).first()
            po.order_date = clock.today() - timedelta(days=days)
            po.received_date = clock.today() - timedelta(days=days)
            db.commit()
        finally:
            db.close()

    def aging_entry(self, sid):
        r = self.call("GET", "/api/purchases/payables-aging")
        assert r.status_code == 200, r.text
        return next(e for e in r.json()["suppliers"] if e["supplier_id"] == sid)

    def pay(self, sid, amount, po_id=None):
        body = {"supplier_id": sid, "amount": amount, "payment_method": "bank"}
        if po_id:
            body["purchase_order_id"] = po_id
        r = self.call("POST", "/api/suppliers/payments", body)
        assert r.status_code == 200, r.text

    def test_on_account_payment_settles_the_oldest_po_first(self):
        # Net 30: receipt 40 days ago is 10 days overdue; receipt today is current
        sid = self.mk_supplier()
        old = self.mk_po(sid, qty=10, cost=20.0)   # 200 owed
        self.receive(old, 10)
        fresh = self.mk_po(sid, qty=10, cost=50.0)  # 500 owed
        self.receive(fresh, 10)
        self.age_po(old, 40)
        e = self.aging_entry(sid)
        self.assertEqual(e["buckets"]["1-30"], 200.0)
        self.assertEqual(e["buckets"]["current"], 500.0)
        # pay 200 on account (no PO): FIFO must clear the overdue PO, not the fresh one
        self.pay(sid, 200)
        e = self.aging_entry(sid)
        self.assertEqual(e["buckets"]["1-30"], 0.0)
        self.assertEqual(e["buckets"]["current"], 500.0)
        self.assertEqual(e["overdue_total"], 0.0)
        self.assertEqual(e["max_days_overdue"], 0)

    def test_po_linked_payment_clears_only_that_po(self):
        sid = self.mk_supplier()
        old = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(old, 10)
        fresh = self.mk_po(sid, qty=10, cost=50.0)
        self.receive(fresh, 10)
        self.age_po(old, 40)
        # pay the FRESH PO by id: the old one stays overdue, the payment is not reallocated
        self.pay(sid, 200, po_id=fresh)
        e = self.aging_entry(sid)
        self.assertEqual(e["buckets"]["1-30"], 200.0)
        self.assertEqual(e["buckets"]["current"], 300.0)
        self.assertEqual(e["overdue_total"], 200.0)
        self.assertEqual(e["max_days_overdue"], 10)

    def test_bucket_boundaries_are_exact(self):
        # Net 30 terms: receipt age 30+od lands in the bucket of od days overdue
        cases = [(1, "1-30"), (30, "1-30"), (31, "31-60"), (60, "31-60"), (61, "61-90"), (90, "61-90"), (91, "90+")]
        for od, bucket in cases:
            with self.subTest(days_overdue=od):
                sid = self.mk_supplier()
                po = self.mk_po(sid, qty=1, cost=100.0)
                self.receive(po, 1)
                self.age_po(po, 30 + od)
                e = self.aging_entry(sid)
                self.assertEqual(e["buckets"][bucket], 100.0, e["buckets"])
                self.assertEqual(e["overdue_total"], 100.0)
                for other in ("current", "1-30", "31-60", "61-90", "90+"):
                    if other != bucket:
                        self.assertEqual(e["buckets"][other], 0.0, (od, e["buckets"]))


if __name__ == "__main__":
    unittest.main()
