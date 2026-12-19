"""A lot number is the one printed on the pack, never one the system makes up (#1462).

A recall names a lot number and quarantines every batch carrying it. If the catalogue fills the field with an
invented `B...` number, the units received under it are invisible to the recall of the printed lot and stay on
sale after the pharmacist has pulled the lot off the shelf. These tests pin the consequence, not only the
refusal: what is still sellable after the recall of the printed lot. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock, EXPIRY  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class NoInventedLotTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def new_med(self, **kw):
        type(self).n += 1
        body = {"name_en": f"Lot Med {self.n}", "name_ar": f"دواء {self.n}", "barcode": f"LOTMED{self.n:04d}",
                "purchase_price": 10, "selling_price": 15, "branch_id": self.branch_id, "expiry_date": EXPIRY}
        body.update(kw)
        return self.call("admin", "POST", "/api/medicines", body)

    def sellable_units(self, med_id):
        """Units a sale can still pick up: active batches that have not expired."""
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == med_id,
                MedicineBatch.status == "active",
                MedicineBatch.expiry_date > clock.today(),
            ).all()
            return sum(b.quantity for b in rows), [b.batch_number for b in rows]
        finally:
            db.close()

    def recall(self, med_id, lot):
        return self.call("admin", "POST", "/api/recalls", {"medicine_id": med_id, "batch_number": lot, "reason": "supplier notice"})

    def test_opening_stock_without_a_printed_lot_is_refused(self):
        r = self.new_med(initial_quantity=10)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_number_required"), r.text)
        self.assertEqual(self.c.get(f"/api/medicines/barcode/LOTMED{self.n:04d}", headers=self.h["admin"]).status_code, 404)

    def test_opening_stock_is_refused_when_the_lot_is_only_spaces(self):
        r = self.new_med(initial_quantity=4, batch_number="   ")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_number_required"), r.text)

    def test_a_recall_of_the_printed_lot_reaches_the_whole_opening_stock(self):
        m = self.new_med(initial_quantity=10, batch_number="LOT-777").json()
        self.assertEqual(self.recall(m["id"], "LOT-777").status_code, 200)
        self.assertEqual(self.sellable_units(m["id"]), (0, []))
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch_id, "items": [{"medicine_id": m["id"], "quantity": 1}],
                                                         "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.json().get("code"), "stock_insufficient", sale.text)

    def test_stock_under_an_invented_lot_would_stay_sellable_after_the_recall(self):
        """The harm this fix removes: today the create invents `B...`, so the LOT-777 recall misses the stock."""
        r = self.new_med(initial_quantity=10)
        if r.status_code == 200:
            m = r.json()
            self.recall(m["id"], "LOT-777")
            units, lots = self.sellable_units(m["id"])
            self.assertEqual(units, 0, f"stock under an invented lot is still on sale after the recall of LOT-777: {lots}")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_number_required"), r.text)

    def test_a_received_lot_that_was_never_printed_is_refused_by_the_order(self):
        """The purchase order path refuses a blank lot, so receiving cannot invent one either."""
        sup = self.mk_supplier()
        m = self.new_med().json()
        po = self.call("admin", "POST", "/api/purchases", {"supplier_id": sup, "branch_id": self.branch_id,
                                                           "items": [{"medicine_id": m["id"], "quantity_ordered": 5, "unit_cost": 10}]}).json()
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po["id"])["items"][0]
        rec = self.call("admin", "POST", f"/api/purchases/{po['id']}/receive",
                        {"items": [{"item_id": item["id"], "quantity_received": 5, "batch_number": "  ", "expiry_date": EXPIRY}]})
        self.assertEqual((rec.status_code, rec.json().get("code")), (400, "batch_number_required"), rec.text)
        self.assertEqual(self.sellable_units(m["id"]), (0, []))
