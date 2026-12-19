"""The rest of a lot is the same lot (#1468).

A supplier ships 10 boxes of LOT-777, the pharmacy receives 4 and the remaining 6 arrive a week later under
the same printed number. The second receipt used to be refused (400 batch_duplicate), so the remainder could
never be booked. It now pours into the batch already on the shelf: quantities add, the batch's purchase price
becomes the weighted average, and the movement for the new delivery carries its own unit cost - no posted row
is rewritten. The same lot under a different expiry is a separate batch, and a recall of the lot must take
every one of them, or the units left on the second expiry stay on sale. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LotReceiptMergeTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def new_med(self):
        type(self).n += 1
        r = self.call("admin", "POST", "/api/medicines", {"name_en": f"Merge Med {self.n}", "name_ar": f"دواء {self.n}",
                                                          "barcode": f"MRG{self.n:04d}", "purchase_price": 10, "selling_price": 15})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def order(self, med, qty=10, cost=10, sup=None):
        sup = sup or self.mk_supplier()
        po = self.call("admin", "POST", "/api/purchases", {"supplier_id": sup, "branch_id": self.branch_id,
                                                           "items": [{"medicine_id": med, "quantity_ordered": qty, "unit_cost": cost}]}).json()
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po["id"])["items"][0]
        return po["id"], item["id"]

    def receive(self, po_id, item_id, qty, lot, expiry):
        return self.call("admin", "POST", f"/api/purchases/{po_id}/receive",
                         {"items": [{"item_id": item_id, "quantity_received": qty, "batch_number": lot,
                                     "expiry_date": expiry}]})

    def batches(self, med):
        db = SessionLocal()
        try:
            return [(b.batch_number, b.expiry_date, b.quantity, b.initial_quantity, float(b.purchase_price), b.status)
                    for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).order_by(MedicineBatch.id).all()]
        finally:
            db.close()

    def movements(self, med):
        db = SessionLocal()
        try:
            return [(m.batch_id, m.quantity_change, float(m.unit_cost), m.reason)
                    for m in db.query(StockMovement).filter(StockMovement.medicine_id == med).order_by(StockMovement.id).all()]
        finally:
            db.close()

    def test_the_remainder_of_a_lot_is_received_into_the_batch_on_the_shelf(self):
        med = self.new_med()
        po, item = self.order(med, 10, 10)
        exp = (clock.today() + timedelta(days=300)).isoformat()
        first = self.receive(po, item, 4, "LOT-777", exp)
        self.assertEqual(first.status_code, 200, first.text)
        po2, item2 = self.order(med, 10, 13)  # the remainder comes dearer on a new order
        second = self.receive(po2, item2, 6, "LOT-777", exp)
        self.assertEqual(second.status_code, 200, second.text)
        rows = self.batches(med)
        self.assertEqual(len(rows), 1, rows)  # one batch, not a refusal and not a second row
        lot, _expiry, qty, initial, price, status = rows[0]
        self.assertEqual((qty, initial, status), (10, 10, "active"))
        self.assertEqual(price, 11.8)  # (4 x 10 + 6 x 13) / 10
        moves = self.movements(med)
        self.assertEqual([(q, c) for _b, q, c, _r in moves], [(4, 10.0), (6, 13.0)])  # the first row keeps its cost

    def test_the_weighted_price_is_rounded_to_the_piaster(self):
        med = self.new_med()
        po, item = self.order(med, 10, 10)
        exp = (clock.today() + timedelta(days=300)).isoformat()
        po2, item2 = self.order(med, 10, 10.33)
        self.assertEqual(self.receive(po, item, 3, "LOT-888", exp).status_code, 200)
        self.assertEqual(self.receive(po2, item2, 7, "LOT-888", exp).status_code, 200)
        self.assertEqual(self.batches(med)[0][4], 10.23)  # (30 + 72.31) / 10 = 10.231

    def test_the_same_lot_with_a_different_expiry_is_a_second_batch_and_the_recall_takes_both(self):
        med = self.new_med()
        exp_a = (clock.today() + timedelta(days=200)).isoformat()
        exp_b = (clock.today() + timedelta(days=400)).isoformat()
        po1, item1 = self.order(med, 5, 10)
        po2, item2 = self.order(med, 5, 10)
        self.assertEqual(self.receive(po1, item1, 5, "LOT-999", exp_a).status_code, 200)
        second = self.receive(po2, item2, 5, "LOT-999", exp_b)
        self.assertEqual(second.status_code, 200, second.text)  # allowed: a different expiry under the same number
        self.assertEqual(len(self.batches(med)), 2, self.batches(med))
        recall = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "LOT-999", "reason": "supplier notice"})
        self.assertEqual(recall.status_code, 200, recall.text)
        self.assertEqual(recall.json()["units_quarantined"], 10)
        self.assertEqual([row[5] for row in self.batches(med)], ["recalled", "recalled"])
        self.assertEqual([row[2] for row in self.batches(med)], [5, 5])  # units stay on the shelf, off sale
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id, "items": [{"medicine_id": med, "quantity": 1}],
                                                         "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.json().get("code"), "stock_insufficient", sale.text)

    def test_an_order_whose_delivery_merged_cannot_be_cancelled_out_of_the_pile(self):
        """Once two deliveries are one batch, reversing one of them would take the other's units with it."""
        med = self.new_med()
        exp = (clock.today() + timedelta(days=300)).isoformat()
        po1, item1 = self.order(med, 10, 10)
        self.assertEqual(self.receive(po1, item1, 4, "LOT-555", exp).status_code, 200)
        po2, item2 = self.order(med, 10, 10)
        self.assertEqual(self.receive(po2, item2, 6, "LOT-555", exp).status_code, 200)
        cancel = self.call("admin", "POST", f"/api/purchases/{po2}/cancel")
        self.assertEqual((cancel.status_code, cancel.json().get("code")), (400, "po_stock_moved"), cancel.text)
        self.assertEqual([(row[2], row[3]) for row in self.batches(med)], [(10, 10)])  # the pile is intact
