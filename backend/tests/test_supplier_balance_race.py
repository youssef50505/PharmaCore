"""Every supplier balance_due write must be computed from the balance read under the row lock: a payment, receipt,
return or cancellation committed on another worker between the read and the write must never be overwritten.
The fix is FOR UPDATE + populate_existing at each load; these tests preload a stale balance into the session's
identity map, change it from another session, then run the operation - the fresh balance must drive the math.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_balrace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'balrace.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, Supplier, User  # noqa: E402
from app.modules.inventory import stock_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service, suppliers_service  # noqa: E402
from app.schemas.purchasing_finance import ReceivePORequest, SupplierPaymentIn, SupplierReturnIn  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)


class SupplierBalanceRace(unittest.TestCase):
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

    def mk_supplier(self, balance):
        # class-level counter: `self.n += 1` would shadow it on the instance and every test would reuse
        # "Race Supplier 1" (the duplicate-name guard refuses that)
        type(self).n += 1
        r = self.c.post("/api/suppliers", headers=self.h,
                        json={"name_en": f"Race Supplier {type(self).__name__} {type(self).n}",
                              "name_ar": f"مورد {type(self).__name__} {type(self).n}"})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        db = SessionLocal()
        try:
            db.execute(update(Supplier).where(Supplier.id == sid).values(balance_due=balance))
            db.commit()
        finally:
            db.close()
        return sid

    def balance(self, sid):
        db = SessionLocal()
        try:
            return db.get(Supplier, sid).balance_due
        finally:
            db.close()

    def other_worker_sets(self, sid, balance):
        """Another worker commits a balance change after our session already read the supplier."""
        db = SessionLocal()
        try:
            db.execute(update(Supplier).where(Supplier.id == sid).values(balance_due=balance))
            db.commit()
        finally:
            db.close()

    def session_with_stale_supplier(self, sid):
        s1 = SessionLocal()
        sup = s1.get(Supplier, sid)  # the operating transaction's early read, now stale after other_worker_sets
        admin = s1.query(User).filter(User.username == "admin").first()
        # the identity map is WEAK: without a strong reference the stale object is garbage-collected and the
        # next query silently loads the fresh row, hiding the race these tests exist to pin
        s1._stale_supplier = sup
        return s1, admin

    def mk_batch(self, sid, qty, cost=10.0, expired=False):
        db = SessionLocal()
        try:
            b = MedicineBatch(
                medicine_id=self.med_id, branch_id=self.branch_id, supplier_id=sid, batch_number=f"BR-{self.n}-{qty}-{sid}",
                expiry_date=clock.today() - timedelta(days=1) if expired else EXPIRY,
                quantity=qty, initial_quantity=qty, purchase_price=cost, selling_price=cost * 2, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def mk_po(self, sid, qty=5, cost=10.0):
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": sid, "branch_id": self.branch_id,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def po_item_id(self, po_id):
        db = SessionLocal()
        try:
            po = db.get(PurchaseOrder, po_id)
            return po.items[0].id
        finally:
            db.close()

    def test_payment_uses_the_fresh_balance(self):
        sid = self.mk_supplier(100.0)
        s1, admin = self.session_with_stale_supplier(sid)  # cached 100
        self.other_worker_sets(sid, 150.0)  # a 50 EGP receipt landed meanwhile
        try:
            suppliers_service.record_supplier_payment(SupplierPaymentIn(supplier_id=sid, amount=100.0), s1, admin)
        finally:
            s1.close()
        self.assertEqual(self.balance(sid), 50.0)  # 150 - 100, not 0 (100 - 100)

    def test_return_uses_the_fresh_balance(self):
        sid = self.mk_supplier(100.0)
        bid = self.mk_batch(sid, 10)
        s1, admin = self.session_with_stale_supplier(sid)  # cached 100
        self.other_worker_sets(sid, 40.0)  # a 60 EGP payment landed meanwhile
        try:
            suppliers_service.return_to_supplier(sid, SupplierReturnIn(batch_id=bid, quantity=2, reason="damaged"), s1, admin)
        finally:
            s1.close()
        self.assertEqual(self.balance(sid), 20.0)  # 40 - 20 applied, not 80 (100 - 20)

    def test_expired_batch_return_uses_the_fresh_balance(self):
        sid = self.mk_supplier(100.0)
        bid = self.mk_batch(sid, 5, expired=True)
        s1, admin = self.session_with_stale_supplier(sid)  # cached 100
        self.other_worker_sets(sid, 20.0)  # an 80 EGP payment landed meanwhile
        try:
            stock_service.handle_expired_batch(bid, "return_supplier", "expired", s1, admin)
        finally:
            s1.close()
        self.assertEqual(self.balance(sid), 0.0)  # 20 - 50 capped at 20 owed, not 50 (100 - 50)

    def test_receive_uses_the_fresh_balance(self):
        sid = self.mk_supplier(100.0)
        po_id = self.mk_po(sid)
        s1, admin = self.session_with_stale_supplier(sid)  # cached 100
        self.other_worker_sets(sid, 40.0)  # a 60 EGP payment landed meanwhile
        try:
            payload = ReceivePORequest(items=[{"item_id": self.po_item_id(po_id), "quantity_received": 5,
                                               "batch_number": f"BR-RCV-{po_id}", "expiry_date": EXPIRY}])
            purchases_service.receive_purchase_order(po_id, payload, s1, admin)
        finally:
            s1.close()
        self.assertEqual(self.balance(sid), 90.0)  # 40 + 50 received, not 150 (100 + 50)

    def test_cancel_uses_the_fresh_balance(self):
        sid = self.mk_supplier(100.0)
        po_id = self.mk_po(sid)
        r = self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h,
                        json={"items": [{"item_id": self.po_item_id(po_id), "quantity_received": 5,
                                         "batch_number": f"BR-CXL-{po_id}", "expiry_date": EXPIRY.isoformat()}]})
        assert r.status_code == 200, r.text  # balance now 150
        s1, admin = self.session_with_stale_supplier(sid)  # cached 150
        self.other_worker_sets(sid, 50.0)  # a 100 EGP payment landed meanwhile
        try:
            purchases_service.cancel_purchase_order(po_id, s1, admin)
        finally:
            s1.close()
        self.assertEqual(self.balance(sid), 0.0)  # 50 - 50 reversed, not 100 (150 - 50)
