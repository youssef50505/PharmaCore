"""A purchase order answers which lots came in on each line (#1784).

The line keeps one batch_number and one expiry_date, so a supplier who delivers in two lots left the order
naming only the second one - the question asked in an inspection, a supplier dispute, or a recall that starts
from an invoice. The receipts are already in the ledger, one purchase movement per receipt, so the order now
lists them per line, and the lots on a line have to add up to what that line received.
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 20  # 2 strips of 10, so the ledger counts tablets and the order counts boxes


class PurchaseOrderReceiptLotsTests(_Base):
    locals().update(_INHERITED)

    bc = 0

    def medicine(self, name):
        type(self).bc += 1
        r = self.call("admin", "POST", "/api/medicines", {
            "name_en": name, "name_ar": name, "barcode": f"LOTS{type(self).bc:05d}", "purchase_price": 30,
            "selling_price": 45, "strips_per_box": 2, "tablets_per_strip": 10})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def two_line_order(self, first_qty=10, second_qty=6):
        sid = self.mk_supplier()
        a = self.medicine(f"Lots A {type(self).n}")
        b = self.medicine(f"Lots B {type(self).n}")
        r = self.call("admin", "POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id,
            "items": [{"medicine_id": a, "quantity_ordered": first_qty, "unit_cost": 30.0},
                      {"medicine_id": b, "quantity_ordered": second_qty, "unit_cost": 20.0}]})
        assert r.status_code == 200, r.text
        return r.json()["id"], a, b

    def receive_line(self, po_id, medicine_id, qty, batch, days):
        item = next(i for i in self.po(po_id)["items"] if i["medicine_id"] == medicine_id)
        expiry = (clock.today() + timedelta(days=days)).isoformat()
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {
            "items": [{"item_id": item["id"], "quantity_received": qty, "batch_number": batch,
                       "expiry_date": expiry}]})
        assert r.status_code == 200, r.text
        return item["id"]

    def item(self, po_id, medicine_id):
        return next(i for i in self.po(po_id)["items"] if i["medicine_id"] == medicine_id)

    def test_a_line_received_in_two_lots_lists_both(self):
        po_id, a, b = self.two_line_order()
        self.receive_line(po_id, a, 10, f"QC-A-{po_id}", 400)
        self.receive_line(po_id, b, 4, f"QC-B1-{po_id}", 500)
        self.receive_line(po_id, b, 2, f"QC-B2-{po_id}", 600)

        line = self.item(po_id, b)
        lots = line["receipt_lots"]
        self.assertEqual([lot["batch_number"] for lot in lots], [f"QC-B1-{po_id}", f"QC-B2-{po_id}"],
                         f"both lots came in on this line, in the order they arrived: {lots}")
        self.assertEqual([lot["boxes"] for lot in lots], [4, 2], lots)
        self.assertEqual([lot["units_per_box"] for lot in lots], [PACK, PACK], "the ledger counts tablets")
        self.assertEqual(sum(lot["boxes"] for lot in lots), line["quantity_received"],
                         f"the lots have to add up to what the line received: {line}")
        # the line itself still keeps the last lot - that is the column this list exists to complete
        self.assertEqual(line["batch_number"], f"QC-B2-{po_id}")

    def test_the_order_lists_every_receipt_across_its_lines(self):
        po_id, a, b = self.two_line_order()
        self.receive_line(po_id, a, 10, f"QC-A-{po_id}", 400)
        self.receive_line(po_id, b, 4, f"QC-B1-{po_id}", 500)
        self.receive_line(po_id, b, 2, f"QC-B2-{po_id}", 600)
        order = self.po(po_id)
        self.assertEqual(len(order["receipt_lots"]), 3, order["receipt_lots"])
        self.assertEqual([lot["boxes"] for lot in order["receipt_lots"]], [10, 4, 2], order["receipt_lots"])

    def test_the_first_lot_keeps_its_own_expiry(self):
        po_id, _a, b = self.two_line_order()
        self.receive_line(po_id, b, 4, f"QC-E1-{po_id}", 500)
        self.receive_line(po_id, b, 2, f"QC-E2-{po_id}", 600)
        lots = self.item(po_id, b)["receipt_lots"]
        self.assertEqual([lot["expiry_date"] for lot in lots],
                         [(clock.today() + timedelta(days=500)).isoformat(),
                          (clock.today() + timedelta(days=600)).isoformat()], lots)

    def test_an_order_that_received_nothing_has_no_lots(self):
        po_id, _a, _b = self.two_line_order()
        order = self.po(po_id)
        self.assertEqual(order["receipt_lots"], [])
        self.assertTrue(all(i["receipt_lots"] == [] for i in order["items"]))
