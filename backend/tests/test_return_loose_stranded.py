"""Loose tablets from an opened box must survive a full-box supplier return or PO cancellation.

A batch's sellable stock is its whole boxes PLUS the loose tablets of an opened one. Returning every
box to the supplier (or cancelling the PO) must not strand or silently destroy the loose tablets:
* return_to_supplier marked the batch 'returned' the moment the boxes hit zero, hiding the loose
  tablets from FEFO, sales and valuation while they still sit on the shelf.
* cancel_purchase_order's untouched-stock check compared only quantity to initial_quantity, so a
  batch that gained loose tablets (a customer tablet return restored to its original unopened
  batch) passed the check and the reversal wiped loose_units to 0 - stock silently dropped.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_loose_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'loose.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service, suppliers_service  # noqa: E402
from app.schemas.purchasing_finance import SupplierReturnIn  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)


class LooseReturnEdge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_id = db.query(Medicine.id).first()[0]
            cls.branch_id = db.query(MedicineBatch.branch_id).first()[0]
            cls.admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id = cls.admin.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk_supplier(self):
        # class-level counter: `self.n += 1` would shadow it on the instance and every test would reuse
        # "Loose Supplier 1" (the duplicate-name guard refuses that)
        type(self).n += 1
        r = self.c.post("/api/suppliers", headers=self.h,
                        json={"name_en": f"Loose Supplier {type(self).__name__} {type(self).n}",
                              "name_ar": f"مورد {type(self).__name__} {type(self).n}"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def mk_received_po(self, sid, boxes=10, cost=10.0):
        """A fully received PO; returns (po_id, batch_id) with the batch at (boxes, loose=0)."""
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": sid, "branch_id": self.branch_id,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": boxes, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        po_id = r.json()["id"]
        db = SessionLocal()
        try:
            item_id = db.get(PurchaseOrder, po_id).items[0].id
        finally:
            db.close()
        r = self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h,
                        json={"items": [{"item_id": item_id, "quantity_received": boxes,
                                         "batch_number": f"LB-{self.n}-{po_id}", "expiry_date": EXPIRY.isoformat()}]})
        assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            return po_id, db.query(MedicineBatch.id).filter(MedicineBatch.purchase_order_id == po_id).first()[0]
        finally:
            db.close()

    def set_loose(self, batch_id, boxes, loose):
        """Simulate sales/returns history: opened box leaves loose tablets on the batch."""
        db = SessionLocal()
        try:
            db.execute(update(MedicineBatch).where(MedicineBatch.id == batch_id)
                       .values(quantity=boxes, loose_units=loose))
            db.commit()
        finally:
            db.close()

    def batch_state(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return b.status, b.quantity, b.loose_units
        finally:
            db.close()

    def admin_user(self, db):
        return db.get(User, self.admin_id)

    def test_full_box_return_keeps_the_loose_tablets_sellable(self):
        sid = self.mk_supplier()
        _, bid = self.mk_received_po(sid, boxes=10, cost=10.0)
        self.set_loose(bid, boxes=9, loose=7)  # one box opened, 3 tablets sold
        db = SessionLocal()
        try:
            out = suppliers_service.return_to_supplier(
                sid, SupplierReturnIn(batch_id=bid, quantity=9, reason="near expiry"), db, self.admin_user(db))
        finally:
            db.close()
        self.assertEqual(out["amount"], 90.0)  # credit covers the 9 returned boxes only
        status, qty, loose = self.batch_state(bid)
        self.assertEqual(qty, 0)
        self.assertEqual(loose, 7)  # the loose tablets must not be touched
        # a batch that still holds stock is not 'returned': FEFO, sales and valuation must keep seeing it
        self.assertEqual(status, "active")

    def test_po_cancel_with_loose_tablets_is_refused_not_wiped(self):
        sid = self.mk_supplier()
        po_id, bid = self.mk_received_po(sid, boxes=10, cost=10.0)
        # a customer tablet return restored loose tablets to the still-unopened batch
        self.set_loose(bid, boxes=10, loose=5)
        db = SessionLocal()
        try:
            with self.assertRaises(ApiError) as ctx:
                purchases_service.cancel_purchase_order(po_id, db, self.admin_user(db))
        finally:
            db.close()
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.code, "po_stock_moved")
        status, qty, loose = self.batch_state(bid)
        self.assertEqual((status, qty, loose), ("active", 10, 5))  # nothing wiped
        db = SessionLocal()
        try:
            self.assertEqual(db.get(PurchaseOrder, po_id).status, "received")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
