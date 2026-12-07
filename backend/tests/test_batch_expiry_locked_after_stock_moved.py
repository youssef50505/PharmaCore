"""A batch's expiry is only editable while the batch is untouched (#1481, extended).

Correcting a mistyped date is safe only while the date is still just a label. Once units have left the batch -
sold at the till, shipped to another branch, or adjusted - the date says what those units were, and rewriting it
can make an expired sale look valid or a valid sale look expired, while moving the batch between the expiry
buckets and the FEFO order the reports and the expiry sweep read. Sold, transferred and adjusted batches therefore
refuse the correction with batch_not_editable, and the refusal tells the operator what to do instead.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class BatchExpiryLockedAfterStockMovedTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def mk(self, qty=10, days=300):
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {"name_en": f"Lock Med {self.n}", "name_ar": f"دواء {self.n}",
                        "barcode": f"LOCKM{self.n:04d}", "purchase_price": 10, "selling_price": 15}).json()
        r = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med["id"], "branch_id": self.branch_id,
                      "batch_number": f"LOCK-LOT-{self.n}", "expiry_date": (clock.today() + timedelta(days=days)).isoformat(),
                      "quantity": qty, "purchase_price": 10})
        self.assertEqual(r.status_code, 200, r.text)
        return med["id"], r.json()["id"]

    def correct(self, bid, days=500):
        return self.call("admin", "PATCH", f"/api/medicines/batches/{bid}",
                         {"expiry_date": (clock.today() + timedelta(days=days)).isoformat()})

    def expiry(self, bid):
        db = SessionLocal()
        try:
            return db.get(MedicineBatch, bid).expiry_date
        finally:
            db.close()

    def test_an_untouched_batch_can_still_be_corrected(self):
        med, bid = self.mk()
        before = self.expiry(bid)
        r = self.correct(bid, 500)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["changed"], r.text)
        self.assertNotEqual(self.expiry(bid), before)

    def test_a_batch_that_has_sold_stock_is_locked(self):
        med, bid = self.mk()
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id,
                         "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.status_code, 200, sale.text)
        before = self.expiry(bid)
        r = self.correct(bid)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_not_editable"), r.text)
        self.assertEqual(self.expiry(bid), before, "a refused correction must not move the date")

    def test_a_batch_shipped_to_another_branch_is_locked(self):
        med, bid = self.mk()
        db = SessionLocal()
        try:
            other = [b.id for b in db.query(Branch).order_by(Branch.id).all() if b.id != self.branch_id][0]
        finally:
            db.close()
        ship = self.call("admin", "POST", "/api/transfers/ship", {"from_branch_id": self.branch_id, "to_branch_id": other,
                         "medicine_id": med, "quantity": 1})
        self.assertEqual(ship.status_code, 200, ship.text)
        before = self.expiry(bid)
        r = self.correct(bid)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_not_editable"), r.text)
        self.assertEqual(self.expiry(bid), before)

    def test_a_batch_that_was_adjusted_is_locked(self):
        med, bid = self.mk()
        adj = self.call("admin", "POST", "/api/inventory/adjust", {"medicine_id": med, "branch_id": self.branch_id,
                        "batch_id": bid, "movement_type": "damage", "quantity": 1, "reason": "broken box"})
        self.assertEqual(adj.status_code, 200, adj.text)
        before = self.expiry(bid)
        r = self.correct(bid)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_not_editable"), r.text)
        self.assertEqual(self.expiry(bid), before)

    def test_the_refusal_tells_the_operator_what_to_do_instead(self):
        med, bid = self.mk()
        self.call("admin", "POST", "/api/inventory/adjust", {"medicine_id": med, "branch_id": self.branch_id, "batch_id": bid,
                    "movement_type": "damage", "quantity": 1, "reason": "broken box"})
        r = self.correct(bid)
        self.assertIn("Add a new batch with the correct expiry", r.json().get("detail", ""), r.text)
