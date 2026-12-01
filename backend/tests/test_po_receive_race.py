"""PO receipt bookkeeping must be computed from the item rows read UNDER the PO row lock: a receive or
payment committed on another worker before the lock wait ended must not be overwritten. The PO row is
re-fetched by PostgreSQL after the wait, but the joined item rows come from the statement's snapshot
(and the ORM identity map can hold them stale too), so quantity_received += computed from them loses the
other worker's receipt - the 'remaining' guard is defeated and more than ordered can be received.
The fix re-reads the item rows under their own FOR UPDATE + populate_existing after the PO lock is held.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_porace_"))
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'porace.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import joinedload  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service, suppliers_service  # noqa: E402
from app.schemas.purchasing_finance import ReceivePORequest, SupplierPaymentIn  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)


class PoReceiveRace(unittest.TestCase):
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

    def mk_po(self, qty=10, cost=10.0):
        type(self).n += 1
        r = self.c.post("/api/suppliers", headers=self.h,
                        json={"name_en": f"PO Race Supplier {self.n}", "name_ar": f"مورد {self.n}"})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": sid, "branch_id": self.branch_id,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        return r.json()["id"], sid

    def receive(self, db, admin, po_id, qty, tag):
        item_id = db.query(PurchaseOrderItem.id).filter(PurchaseOrderItem.purchase_order_id == po_id).first()[0]
        payload = ReceivePORequest(items=[{"item_id": item_id, "quantity_received": qty,
                                           "batch_number": f"BN-{po_id}-{tag}", "expiry_date": EXPIRY}])
        purchases_service.receive_purchase_order(po_id, payload, db, admin)

    def received_count(self, po_id):
        db = SessionLocal()
        try:
            return db.query(PurchaseOrderItem).filter(PurchaseOrderItem.purchase_order_id == po_id).first().quantity_received
        finally:
            db.close()

    def test_two_receives_keep_both_workers_units(self):
        po_id, _ = self.mk_po(qty=10, cost=10.0)
        s1 = SessionLocal()
        # the receiving transaction's early read of the PO with its items (quantity_received 0), held strongly
        # because the identity map is WEAK: without a strong reference the stale objects are garbage-collected
        # and the next query silently loads the fresh rows, hiding the race this test exists to pin
        po1 = s1.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(PurchaseOrder.id == po_id).first()
        s1._stale_po = po1
        s1._stale_items = list(po1.items)
        admin1 = s1.query(User).filter(User.username == "admin").first()

        s2 = SessionLocal()  # another worker receives 5 units and commits first
        try:
            admin2 = s2.query(User).filter(User.username == "admin").first()
            self.receive(s2, admin2, po_id, 5, "A")
            s2.commit()
        finally:
            s2.close()

        try:
            self.receive(s1, admin1, po_id, 3, "B")  # must see the 5, not the cached 0
            s1.commit()
        finally:
            s1.close()
        self.assertEqual(self.received_count(po_id), 8)  # 5 + 3; the stale read writes 3 and loses the 5

    def test_payment_sees_the_fresh_received_value(self):
        po_id, sid = self.mk_po(qty=10, cost=10.0)
        s1 = SessionLocal()
        po1 = s1.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(PurchaseOrder.id == po_id).first()
        s1._stale_po = po1
        s1._stale_items = list(po1.items)  # cached with quantity_received 0
        admin1 = s1.query(User).filter(User.username == "admin").first()

        s2 = SessionLocal()  # another worker receives everything: 100 EGP is now owed on the PO
        try:
            admin2 = s2.query(User).filter(User.username == "admin").first()
            self.receive(s2, admin2, po_id, 10, "C")
            s2.commit()
        finally:
            s2.close()

        try:
            suppliers_service.record_supplier_payment(
                SupplierPaymentIn(supplier_id=sid, purchase_order_id=po_id, amount=50.0), s1, admin1)
            s1.commit()
        finally:
            s1.close()
        db = SessionLocal()  # the stale read computed po_open from 0 received and refused the payment
        try:
            self.assertEqual(db.get(PurchaseOrder, po_id).paid_amount, 50.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
