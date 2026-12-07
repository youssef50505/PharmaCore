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

    def order(self, med, qty=10, cost=10):
        sup = self.mk_supplier()
        po = self.call("admin", "POST", "/api/purchases", {"supplier_id": sup, "branch_id": self.branch_id,
                                                           "items": [{"medicine_id": med, "quantity_ordered": qty, "unit_cost": cost}]}).json()
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po["id"])["items"][0]
        return po["id"], item["id"]

    def receive(self, po_id, item_id, qty, lot, expiry):
        return self.call("admin", "POST", f"/api/purchases/{po_id}/receive",
                         {"items": [{"item_id": item_id, "quantity_received": qty, "batch_number": lot, "expiry_date": expiry}]})

    def lot_batch_id(self, med, lot):
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med, MedicineBatch.batch_number == lot).all()
            self.assertEqual(len(rows), 1, "the two receipts must land in one batch")
            return rows[0].id
        finally:
            db.close()

    def test_two_receipts_of_the_same_lot_do_not_lock_the_date(self):
        """#1468: a supplier ships 10, 4 arrive now and 6 later under the same printed number.

        Both rows are incoming, so nothing has left the batch and its date is still only a label: correcting a
        typo must stay possible. Counting ledger rows instead of outgoing stock refused this and left the operator
        no way to fix a wrong year except writing off stock that had not expired.
        """
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {"name_en": f"Lock Merge {self.n}", "name_ar": f"دمج {self.n}",
                        "barcode": f"LOCKMRG{self.n:04d}", "purchase_price": 10, "selling_price": 15}).json()["id"]
        expiry = (clock.today() + timedelta(days=300)).isoformat()
        po1, item1 = self.order(med, qty=10)
        self.assertEqual(self.receive(po1, item1, 4, "LOCK-MERGE-1", expiry).status_code, 200)
        po2, item2 = self.order(med, qty=6)
        r2 = self.receive(po2, item2, 6, "LOCK-MERGE-1", expiry)
        self.assertEqual(r2.status_code, 200, r2.text)

        bid = self.lot_batch_id(med, "LOCK-MERGE-1")
        before = self.expiry(bid)
        r = self.correct(bid, 500)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["changed"], r.text)
        self.assertNotEqual(self.expiry(bid), before)

    def test_a_lot_that_arrived_in_two_transfers_does_not_lock_the_date(self):
        """#1790: the same lot shipped to one branch twice.

        Both rows into the destination are incoming, so its date is still only a label and correcting a typo must
        stay possible. The transfer path added `quantity` without `initial_quantity`, so the second shipment made the
        lot look like stock had left it: the correction was refused as batch_not_editable, and the remedy that
        refusal names - create the lot again with the right date - was refused as batch_duplicate. The receiving
        branch was stuck with a wrong expiry on stock it had legitimately received.
        """
        type(self).n += 1
        med, bid = self.mk(qty=2)
        db = SessionLocal()
        try:
            other = [b.id for b in db.query(Branch).order_by(Branch.id).all() if b.id != self.branch_id][0]
        finally:
            db.close()
        for _ in range(2):
            ship = self.call("admin", "POST", "/api/transfers/ship", {"from_branch_id": self.branch_id,
                             "to_branch_id": other, "medicine_id": med, "quantity": 1})
            self.assertEqual(ship.status_code, 200, ship.text)
            rec = self.call("admin", "POST", f"/api/transfers/{ship.json()['id']}/receive", {})
            self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            dest = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med,
                                                  MedicineBatch.branch_id == other).one()
            dest_id = dest.id
            self.assertEqual((dest.quantity, dest.initial_quantity), (2, 2),
                             "a second shipment of the same lot is another receipt, not stock that left it")
        finally:
            db.close()
        before = self.expiry(dest_id)
        r = self.correct(dest_id, 500)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["changed"], r.text)
        self.assertNotEqual(self.expiry(dest_id), before)

    def test_a_lot_that_arrived_twice_and_then_sold_is_still_locked(self):
        """The other direction: two receipts plus one sale must refuse the correction."""
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {"name_en": f"Lock Merge Sold {self.n}", "name_ar": f"دمج بيع {self.n}",
                        "barcode": f"LOCKMRGS{self.n:04d}", "purchase_price": 10, "selling_price": 15}).json()["id"]
        expiry = (clock.today() + timedelta(days=300)).isoformat()
        po1, item1 = self.order(med, qty=10)
        self.assertEqual(self.receive(po1, item1, 4, "LOCK-MERGE-2", expiry).status_code, 200)
        po2, item2 = self.order(med, qty=6)
        self.assertEqual(self.receive(po2, item2, 6, "LOCK-MERGE-2", expiry).status_code, 200)
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id,
                         "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.status_code, 200, sale.text)

        bid = self.lot_batch_id(med, "LOCK-MERGE-2")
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
