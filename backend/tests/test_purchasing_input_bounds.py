"""Purchasing inputs are bounded: oversized numbers and text answer 422 (not a database 500), blank or invalid
suppliers and empty orders are refused. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class PurchasingInputBoundsTests(_Base):
    locals().update(_INHERITED)

    def supplier(self, **kw):
        body = {"name_en": "Bounds Co", "name_ar": "مورد", **kw}
        return self.call("admin", "POST", "/api/suppliers", body)

    def test_supplier_text_is_bounded_and_blank_names_refused(self):
        for kw in ({"name_en": "Z" * 500}, {"name_ar": "ز" * 500}, {"name_en": "   "}, {"phone": "x" * 200}, {"address": "a" * 5000}, {"email": "e" * 400}, {"payment_terms": "t" * 500}):
            r = self.supplier(**kw)
            self.assertEqual(r.status_code, 422, (kw, r.status_code, r.text[:150]))
        self.assertEqual(self.supplier(name_en=" Trimmed Co ").json()["name_en"], "Trimmed Co")

    def test_purchase_order_numbers_and_empty_items(self):
        sid = self.supplier(name_en="PO Bounds").json()["id"]
        item = {"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}
        base = {"supplier_id": sid, "branch_id": self.branch_id}
        self.assertEqual(self.call("admin", "POST", "/api/purchases", {**base, "items": []}).json()["code"], "po_empty")
        for body in ({**base, "items": [{**item, "quantity_ordered": 10**12}]}, {**base, "items": [item], "notes": "n" * 5000}):
            r = self.call("admin", "POST", "/api/purchases", body)
            self.assertEqual(r.status_code, 422, (body.get("notes", "")[:5], r.status_code, r.text[:150]))

    def test_receive_and_return_quantities_are_bounded(self):
        sid = self.supplier(name_en="Recv Bounds").json()["id"]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": [{"medicine_id": self.med_id, "quantity_ordered": 5, "unit_cost": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        po = r.json()
        iid = (po.get("items") or [{}])[0].get("id", 1)
        recv = {"items": [{"item_id": iid, "quantity_received": 10**12, "batch_number": "B", "expiry_date": "2030-01-01"}]}
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po['id']}/receive", recv).status_code, 422)
        recv["items"][0].update(quantity_received=1, batch_number="b" * 300)
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po['id']}/receive", recv).status_code, 422)
        ret = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", {"batch_id": 1, "quantity": 10**12, "reason": "x"})
        self.assertEqual(ret.status_code, 422, ret.text[:150])

    def test_po_total_matches_the_stored_line_costs(self):
        """A unit cost with more than 2 decimals is stored rounded; the order total must be built from the stored cost."""
        sid = self.supplier(name_en="Rounding Co").json()["id"]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": [
            {"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": 0.333},
            {"medicine_id": self.med_id, "quantity_ordered": 5, "unit_cost": 0.004}]})
        self.assertEqual(r.status_code, 200, r.text)
        po = [p for p in self.call("admin", "GET", "/api/purchases?limit=50").json() if p["id"] == r.json()["id"]][0]
        stored = sum(round(i["quantity_ordered"] * i["unit_cost"], 2) for i in po["items"])
        self.assertEqual(po["total_amount"], round(stored, 2))
        self.assertEqual(po["total_amount"], 0.99)
