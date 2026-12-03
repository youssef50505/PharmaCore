"""A supplier return typed into the inventory adjustment screen must not take the stock off the shelf while
leaving the payable on the books. The adjustment screen has no supplier and no credit note, so it must send the
user to the supplier return flow instead of booking a one-sided movement. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement, Supplier  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}  # only this module's own tests run here


class AdjustSupplierReturnTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def _batch_with_supplier(self, balance=100.0, qty=10):
        type(self).n += 1  # the shard database is shared, so the batch number must be unique per test
        s = self.mk_supplier()
        db = SessionLocal()
        try:
            db.query(Supplier).filter(Supplier.id == s).update({"balance_due": balance})
            b = MedicineBatch(medicine_id=self.med_id, branch_id=self.branch_id, supplier_id=s,
                              batch_number=f"SUP-RET-{type(self).n}", expiry_date=clock.today() + timedelta(days=200),
                              quantity=qty, initial_quantity=qty, purchase_price=5, selling_price=9, status="active")
            db.add(b)
            db.commit()
            bid = b.id
        finally:
            db.close()
        return s, bid

    def _adjust(self, bid, mtype, qty):
        return self.call("admin", "POST", "/api/inventory/adjust", {
            "medicine_id": self.med_id, "branch_id": self.branch_id, "batch_id": bid,
            "quantity": qty, "movement_type": mtype, "reason": "back to supplier"})

    def test_supplier_return_through_adjustment_is_refused(self):
        s, bid = self._batch_with_supplier()
        r = self._adjust(bid, "return_supplier", 4)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "use_supplier_return")
        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, bid).quantity, 10)  # nothing left the shelf
            self.assertEqual(db.query(StockMovement).filter(StockMovement.batch_id == bid).count(), 0)
            self.assertEqual(float(db.get(Supplier, s).balance_due), 100.0)  # and no half-booked credit either
        finally:
            db.close()

    def test_plain_adjustments_still_work(self):
        _s, bid = self._batch_with_supplier()
        self.assertEqual(self._adjust(bid, "adjustment_out", 3).status_code, 200)
        self.assertEqual(self._adjust(bid, "damage", 2).status_code, 200)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, bid).quantity, 5)
        finally:
            db.close()
