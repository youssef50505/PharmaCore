"""A batch's expiry is editable, whatever has already left the batch (#1902, narrowing #1481).

The correction used to be refused once any unit had sold, moved or been adjusted, and the refusal named a way out -
"add a new batch with the correct expiry for the stock that is left, then write this one off" - that the add guard
then refused (batch_duplicate), because the guard ignored the expiry while the unique index includes it. The only
order that worked was write-off first: four good boxes booked as a 200.00 loss, the sale's own profit erased, and
the lot's history split in two. A wrong expiry on a shelf is a safety problem, so the correction is allowed; what
still refuses is a date that another row of the same lot already carries - and that refusal names the date
that is taken and the way out, because the old sentence ("the batch already exists") was about the row the
user was editing and told them nothing to do (#1906). Isolated temporary SQLite database."""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import Branch, Expense  # noqa: E402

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

    def test_a_batch_that_has_sold_stock_can_still_have_its_expiry_corrected(self):
        """#1902: a supplier's corrected date reaches a lot that has already sold, and costs nothing.

        The four boxes that are left keep their count and their cost, and no expense is booked: nothing was lost,
        the date was wrong.
        """
        med, bid = self.mk(qty=5)
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id,
                         "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.status_code, 200, sale.text)
        before = self.expiry(bid)
        db = SessionLocal()
        try:
            left, price, expenses = (db.get(MedicineBatch, bid).quantity, db.get(MedicineBatch, bid).purchase_price,
                                     db.query(Expense).count())
        finally:
            db.close()
        r = self.correct(bid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["changed"], r.text)
        self.assertNotEqual(self.expiry(bid), before)
        db = SessionLocal()
        try:
            batch = db.get(MedicineBatch, bid)
            self.assertEqual((batch.quantity, batch.purchase_price), (left, price),
                             "the stock that is left keeps its count and its cost")
            self.assertEqual(db.query(Expense).count(), expenses, "a corrected date must not book an expense")
        finally:
            db.close()

    def test_a_batch_shipped_to_another_branch_can_still_have_its_expiry_corrected(self):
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
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(self.expiry(bid), before)

    def test_a_batch_that_was_adjusted_can_still_have_its_expiry_corrected(self):
        med, bid = self.mk()
        adj = self.call("admin", "POST", "/api/inventory/adjust", {"medicine_id": med, "branch_id": self.branch_id,
                        "batch_id": bid, "movement_type": "damage", "quantity": 1, "reason": "broken box"})
        self.assertEqual(adj.status_code, 200, adj.text)
        before = self.expiry(bid)
        r = self.correct(bid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(self.expiry(bid), before)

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

    def test_a_lot_that_arrived_twice_and_then_sold_can_still_be_corrected(self):
        """Two receipts plus one sale: the date is still the supplier's, and still correctable."""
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
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(self.expiry(bid), before)

    def test_a_new_lot_with_the_same_number_and_a_corrected_expiry_is_allowed(self):
        """#1902's red test: the supplier's corrected date is a new lot row, which the index already allows."""
        med, bid = self.mk(qty=5)
        db = SessionLocal()
        try:
            batch = db.get(MedicineBatch, bid)
            number, price = batch.batch_number, batch.purchase_price
        finally:
            db.close()
        corrected = (clock.today() + timedelta(days=400)).isoformat()
        r = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med, "branch_id": self.branch_id,
                      "batch_number": number, "expiry_date": corrected, "quantity": 4, "purchase_price": price})
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_new_lot_with_the_same_number_and_the_same_expiry_is_refused(self):
        med, bid = self.mk(qty=5)
        db = SessionLocal()
        try:
            batch = db.get(MedicineBatch, bid)
            number, expiry, price = batch.batch_number, batch.expiry_date.isoformat(), batch.purchase_price
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med, "branch_id": self.branch_id,
                      "batch_number": number, "expiry_date": expiry, "quantity": 1, "purchase_price": price})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_duplicate"), r.text)

    def test_correcting_onto_a_date_another_row_of_the_same_lot_carries_is_refused(self):
        med, bid = self.mk(qty=5)
        db = SessionLocal()
        try:
            batch = db.get(MedicineBatch, bid)
            number, price = batch.batch_number, batch.purchase_price
        finally:
            db.close()
        second = (clock.today() + timedelta(days=400)).isoformat()
        r2 = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med, "branch_id": self.branch_id,
                       "batch_number": number, "expiry_date": second, "quantity": 1, "purchase_price": price})
        self.assertEqual(r2.status_code, 200, r2.text)
        r = self.call("admin", "PATCH", f"/api/medicines/batches/{bid}", {"expiry_date": second})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_duplicate"), r.text)
        # #1906: the refusal names the field in conflict and the way out, instead of telling the user that the batch
        # they are editing already exists
        message = r.json().get("detail") or r.text
        self.assertIn(date.fromisoformat(second).strftime("%d/%m/%Y"), message)
        self.assertIn("Choose a different expiry date for this batch", message)
        self.assertNotIn("already exists for this medicine at this branch.", message)
        db = SessionLocal()
        try:
            untouched = db.get(MedicineBatch, bid)
            self.assertNotEqual(untouched.expiry_date.isoformat(), second)
            self.assertEqual(untouched.quantity, 5)
        finally:
            db.close()

    def test_the_add_guard_names_the_date_and_what_to_do_too(self):
        """#1906, second half: the add path refused the same way, so the advice it gave could not be followed.

        "Use the supplier's exact batch number or correct the existing batch" was the whole sentence, and a user who
        tried to add the corrected date got the same "already exists". The add guard allows the same number with a
        different expiry (that is the correction route); what it refuses is the identical number and date, and it
        now says which date is taken and where the stock belongs.
        """
        med, bid = self.mk(qty=5)
        db = SessionLocal()
        try:
            batch = db.get(MedicineBatch, bid)
            number, expiry, price = batch.batch_number, batch.expiry_date.isoformat(), batch.purchase_price
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med, "branch_id": self.branch_id,
                      "batch_number": number, "expiry_date": expiry, "quantity": 1, "purchase_price": price})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_duplicate"), r.text)
        message = r.json().get("detail") or r.text
        self.assertIn(date.fromisoformat(expiry).strftime("%d/%m/%Y"), message)
        self.assertIn("Add the stock to that batch", message)
        # and the correction the sentence points at really is allowed: same number, different date
        other = (clock.today() + timedelta(days=420)).isoformat()
        r2 = self.call("admin", "POST", "/api/medicines/batches", {"medicine_id": med, "branch_id": self.branch_id,
                       "batch_number": number, "expiry_date": other, "quantity": 1, "purchase_price": price})
        self.assertEqual(r2.status_code, 200, r2.text)
