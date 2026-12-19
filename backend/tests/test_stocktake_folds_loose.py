"""A count of boxes plus loose tablets is one stock figure (#1469).

A pack of 30 counted as 1 box and 40 loose tablets is 70 tablets, which is 2 boxes and 10 loose. The count
used to store the numbers as typed, so the batch held one whole box and 40 tablets: the tablets were worth a
box and a third but no box sale could reach them, and the next two-box sale was refused while the shelf held
enough. Applying a count now folds the tablets into boxes. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 30  # 3 strips of 10


class StocktakeFoldTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def mk(self, quantity=1):
        """A medicine packed 30 to the box, with one batch holding `quantity` boxes."""
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {
            "name_en": f"Fold Med {self.n}", "name_ar": f"دواء {self.n}", "barcode": f"FOLD{self.n:04d}",
            "purchase_price": 30, "selling_price": 45, "strips_per_box": 3, "tablets_per_strip": 10}).json()
        raw = self.call("admin", "POST", "/api/medicines/batches", {
            "medicine_id": med["id"], "branch_id": self.branch_id, "batch_number": f"FOLD-LOT-{self.n}",
            "expiry_date": (clock.today() + timedelta(days=300)).isoformat(), "quantity": quantity,
            "purchase_price": 30, "selling_price": 45})
        self.assertEqual(raw.status_code, 200, raw.text)
        return med["id"], raw.json()["id"]

    def row(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return b.quantity, b.loose_units or 0
        finally:
            db.close()

    def count(self, batch_id, boxes, loose):
        return self.call("admin", "POST", "/api/inventory/stocktake",
                         [{"batch_id": batch_id, "physical_quantity": boxes, "physical_loose": loose}])

    def sell(self, med_id, boxes):
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        return self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id,
                                                         "items": [{"medicine_id": med_id, "quantity": boxes}],
                                                         "payment_method": "cash", "amount_paid": 100000})

    def test_a_count_of_one_box_and_forty_loose_is_two_boxes_and_ten_loose(self):
        med, batch = self.mk()
        r = self.count(batch, 1, 40)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.row(batch), (2, 10))  # 1 x 30 + 40 = 70 tablets = 2 boxes + 10

    def test_the_next_box_sale_goes_through_after_the_count(self):
        med, batch = self.mk()
        self.assertEqual(self.count(batch, 1, 40).status_code, 200)
        sale = self.sell(med, 2)  # the shelf holds 70 tablets: two full boxes are there to sell
        self.assertEqual(sale.status_code, 200, sale.text)

    def test_the_count_is_still_reported_as_the_boxes_it_folded(self):
        med, batch = self.mk()
        body = self.count(batch, 1, 40).json()
        self.assertEqual(body["adjusted_count"], 1, body)
        line = body["results"][0]
        self.assertEqual((line["new_quantity"], line["new_loose_units"]), (2, 10), line)
        self.assertEqual(line["variance"], 1, line)  # one box counted in, the tablets folded into it
