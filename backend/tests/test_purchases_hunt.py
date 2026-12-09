"""Adversarial probes on purchases and payables: empty receipts, payments against the wrong PO,
cancel after payment, partial-receipt aging, duplicate overdue alerts. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_phunt_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'phunt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from support import ExactTestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import clock  # noqa: E402
from app.modules.platform.alerts import scan_alerts  # noqa: E402
from app.models import Medicine, MedicineBatch, Notification, PurchaseOrder, Supplier, SystemSetting, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123")}
EXPIRY = (clock.today() + timedelta(days=365)).isoformat()


class PurchaseHuntTests(unittest.TestCase):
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
        cls.c = ExactTestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def mk_supplier(self, role="admin"):
        # class-level counter plus the module/class name: `self.n += 1` would shadow the counter on the
        # instance and every test would reuse "Test Supplier 1", and a shared shard database spans files,
        # so the name must be unique across the whole shard (the duplicate-name guard refuses repeats)
        type(self).n += 1
        tag = f"{type(self).__module__}.{type(self).__name__}.{type(self).n}"
        r = self.call(role, "POST", "/api/suppliers",
                      {"name_en": f"Test Supplier {tag}", "name_ar": f"مورد {tag}"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def mk_po(self, supplier_id, qty=10, cost=25.0, role="admin"):
        r = self.call(role, "POST", "/api/purchases",
                      {"supplier_id": supplier_id, "branch_id": self.branch_id,
                       "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def po(self, po_id):
        r = self.call("admin", "GET", "/api/purchases")
        return next(p for p in r.json() if p["id"] == po_id)

    def supplier(self, sid):
        r = self.call("admin", "GET", "/api/suppliers")
        return next(s for s in r.json() if s["id"] == sid)

    def receive(self, po_id, qty, role="admin", batch="B1", expiry=EXPIRY):
        item_id = self.po(po_id)["items"][0]["id"]
        return self.call(role, "POST", f"/api/purchases/{po_id}/receive",
                         {"items": [{"item_id": item_id, "quantity_received": qty,
                                     "batch_number": batch, "expiry_date": expiry}]})

    def pay(self, body):
        return self.call("admin", "POST", "/api/suppliers/payments", body)

    def test_01_empty_receipt_is_rejected_and_changes_nothing(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=5, cost=10.0)
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {"items": []})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.po(po_id)["status"], "pending")

    def test_02_payment_must_name_a_live_received_po(self):
        sid = self.mk_supplier()
        cancelled = self.mk_po(sid, qty=1, cost=10.0)
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{cancelled}/cancel").status_code, 200)
        pending = self.mk_po(sid, qty=1, cost=10.0)
        good = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(good, 10, batch="HPAY1")
        self.assertEqual(self.supplier(sid)["balance_due"], 200.0)
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": cancelled, "amount": 5}).status_code, 400)
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": pending, "amount": 5}).status_code, 400)
        self.assertEqual(self.supplier(sid)["balance_due"], 200.0)

    def test_03_payment_cannot_exceed_the_named_po_outstanding(self):
        sid = self.mk_supplier()
        a = self.mk_po(sid, qty=10, cost=10.0)   # 100
        b = self.mk_po(sid, qty=10, cost=30.0)   # 300
        self.receive(a, 10, batch="HEX1")
        self.receive(b, 10, batch="HEX2")
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": a, "amount": 150}).status_code, 400)
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": a, "amount": 100}).status_code, 200)
        self.assertEqual(self.po(a)["paid_amount"], 100.0)
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": a, "amount": 1}).status_code, 400)
        # on-account payment (no PO) still works for the rest
        self.assertEqual(self.pay({"supplier_id": sid, "amount": 300}).status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)

    def test_04_cancel_after_payment_is_refused_and_keeps_stock_and_balance(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=4, cost=15.0)
        self.receive(po_id, 4, batch="HCAN1")
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": po_id, "amount": 60}).status_code, 200)
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/cancel")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.po(po_id)["status"], "received")
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po_id).one()
            self.assertEqual((b.quantity, b.status), (4, "active"))
        finally:
            db.close()

    def test_05_partial_po_aging_uses_received_value_not_ordered_value(self):
        sid = self.mk_supplier()  # Net 30
        old = self.mk_po(sid, qty=100, cost=10.0)      # ordered 1000, only 10 received = 100
        self.receive(old, 10, batch="HAG1")
        fresh = self.mk_po(sid, qty=10, cost=50.0)     # received 500
        self.receive(fresh, 10, batch="HAG2")
        db = SessionLocal()
        try:
            p = db.query(PurchaseOrder).filter(PurchaseOrder.id == old).first()
            p.order_date = clock.today() - timedelta(days=50)
            p.received_date = clock.today() - timedelta(days=50)
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.supplier(sid)["balance_due"], 600.0)
        r = self.call("admin", "GET", "/api/purchases/payables-aging")
        e = next(x for x in r.json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual(e["overdue_total"], 100.0)
        self.assertEqual(e["buckets"]["current"], 500.0)

    def test_06_overdue_alert_is_one_notification_and_respects_the_rule_switch(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(po_id, 10, batch="HAL1")
        db = SessionLocal()
        try:
            db.query(Notification).filter(Notification.category == "payables_overdue").delete()
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).first()
            po.order_date = po.received_date = clock.today() - timedelta(days=45)
            db.commit()
            self.call("admin", "GET", "/api/purchases/payables-aging")
            scan_alerts(db)
            self.assertEqual(db.query(Notification).filter(Notification.category == "payables_overdue").count(), 1)
            # owner switched the payables rule off: polling the aging page must not create alerts
            db.query(Notification).filter(Notification.category == "payables_overdue").delete()
            db.merge(SystemSetting(key="alert_payables", value="0"))
            db.commit()
            self.call("admin", "GET", "/api/purchases/payables-aging")
            self.assertEqual(db.query(Notification).filter(Notification.category == "payables_overdue").count(), 0)
            db.merge(SystemSetting(key="alert_payables", value="1"))
            db.commit()
        finally:
            db.close()

    def test_07_balance_matches_receipts_minus_payments_after_mixed_flow(self):
        sid = self.mk_supplier()
        a = self.mk_po(sid, qty=10, cost=7.5)
        self.receive(a, 4, batch="HBAL1")
        self.receive(a, 6, batch="HBAL2")
        self.assertEqual(self.pay({"supplier_id": sid, "purchase_order_id": a, "amount": 33.33}).status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 41.67)
        self.assertEqual(self.pay({"supplier_id": sid, "amount": 41.68}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

    def test_07_partial_po_due_date_runs_from_the_first_receipt(self):
        """Ordered 60 days ago, first goods received today: Net 30 means it is not overdue yet."""
        sid = self.mk_supplier()  # Net 30
        po_id = self.mk_po(sid, qty=100, cost=10.0)
        self.receive(po_id, 10, batch="HAG7")
        db = SessionLocal()
        try:
            p = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).first()
            p.order_date = clock.today() - timedelta(days=60)
            db.commit()
        finally:
            db.close()
        e = next(x for x in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual((e["balance_due"], e["overdue_total"], e["buckets"]["current"]), (100.0, 0.0, 100.0))
