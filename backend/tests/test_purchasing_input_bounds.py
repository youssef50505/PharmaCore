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

    def test_a_multi_line_order_total_is_the_sum_of_its_rounded_lines(self):
        """An order's stored total is its rounded lines added up, not the raw entry rounded once at the end.

        Three costs that each carry a fraction of a piaster: rounding at the end would price the order at 27.99 while
        the three lines add up to 28.03, and the receipt would not tie to the order.
        """
        from decimal import Decimal
        from support import dec
        sid = self.supplier(name_en="Piaster Co").json()["id"]
        items = [{"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": 1.005},
                 {"medicine_id": self.med_id, "quantity_ordered": 7, "unit_cost": 2.004},
                 {"medicine_id": self.med_id, "quantity_ordered": 11, "unit_cost": 0.995}]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        po = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == r.json()["id"])
        # the lines come back in whatever order the database returns them, so compare the set of costs
        self.assertEqual(sorted(dec(i["unit_cost"]) for i in po["items"]), sorted([dec(1.01), dec(2.00), dec(1.00)]))
        lines = sum((dec(i["quantity_ordered"]) * dec(i["unit_cost"]) for i in po["items"]), Decimal("0"))
        self.assertEqual(dec(po["total_amount"]), lines)
        self.assertEqual(dec(po["total_amount"]), dec(28.03))

    def test_arabic_digits_in_a_quantity_and_a_cost_are_read_as_numbers(self):
        """A clerk on an Arabic keyboard types ٢ and ١.٥٠: the order is two boxes at 1.50, and it adds up to 3.00."""
        from support import dec
        sid = self.supplier(name_en="Arabic Keys Co").json()["id"]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                     "items": [{"medicine_id": self.med_id, "quantity_ordered": "٢", "unit_cost": "١.٥٠"}]})
        self.assertEqual(r.status_code, 200, r.text)
        po = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == r.json()["id"])
        line = po["items"][0]
        self.assertEqual(line["quantity_ordered"], 2)
        self.assertEqual(dec(line["unit_cost"]), dec(1.50))
        self.assertEqual(dec(po["total_amount"]), dec(3.00))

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

    def test_supplier_phone_and_null_updates_are_refused(self):
        for bad in ("abc!!", "12 ab"):
            self.assertEqual(self.supplier(phone=bad).status_code, 422, bad)
        ok = self.supplier(name_en="Phone Co", phone="+20 (100) ١٢٣-4567")
        self.assertEqual(ok.status_code, 200, ok.text)
        sid = ok.json()["id"]
        for field in ("name_en", "name_ar", "phone", "payment_terms", "email"):
            r = self.call("admin", "PUT", f"/api/suppliers/{sid}", {field: None})
            self.assertEqual(r.status_code, 422, (field, r.status_code, r.text[:120]))
        self.assertEqual(self.call("admin", "PUT", f"/api/suppliers/{sid}", {"phone": "zzz"}).status_code, 422)
        keep = self.call("admin", "PUT", f"/api/suppliers/{sid}", {"contact_person": "Ali"})
        self.assertEqual(keep.status_code, 200, keep.text)
        self.assertEqual(keep.json()["phone"], "+20 (100) ١٢٣-4567")

    def test_po_total_uses_the_stored_two_decimal_cost(self):
        """Before: 1000 x 1.005 gave a 1005.00 total but the line stored 1.01, so receiving owed 1010.00."""
        sid = self.supplier(name_en="Subcent Co").json()["id"]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": [{"medicine_id": self.med_id, "quantity_ordered": 1000, "unit_cost": 1.005}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        po = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po_id)
        line = po["items"][0]
        self.assertEqual(line["unit_cost"], 1.01)
        self.assertEqual(po["total_amount"], round(line["quantity_ordered"] * line["unit_cost"], 2))
        self.assertEqual(po["total_amount"], 1010.0)
        item_id = line["id"]
        exp = (_hunt.clock.today().replace(year=_hunt.clock.today().year + 1)).isoformat()
        rec = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {"items": [{"item_id": item_id, "quantity_received": 1000, "batch_number": "SUBC1", "expiry_date": exp}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        self.assertEqual(rec.json()["received_value"], po["total_amount"])

    def test_supplier_payment_text_is_bounded(self):
        sid = self.supplier(name_en="Pay Bounds").json()["id"]
        for kw in ({"payment_method": "x" * 41}, {"reference_no": "r" * 81}, {"notes": "n" * 256}):
            r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 1, **kw})
            self.assertEqual(r.status_code, 422, (kw, r.status_code, r.text[:120]))
    def test_default_selling_price_updates_even_when_cost_is_unchanged(self):
        """Before: the batch got the new price but the medicine default only moved when the cost also changed."""
        from app.core.database import SessionLocal
        from app.models import Medicine
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.id == self.med_id).first()
            cost = float(med.purchase_price)
            before = float(med.selling_price)
        finally:
            db.close()
        new_price = round(before + 7.0, 2)
        sid = self.supplier(name_en="Same Cost Co").json()["id"]
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": [{"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        item_id = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po_id)["items"][0]["id"]
        rec = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {"items": [{"item_id": item_id, "quantity_received": 3, "batch_number": "SAMECOST1", "expiry_date": _hunt.EXPIRY, "update_default_selling_price": True, "new_default_selling_price": new_price}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            self.assertEqual(float(db.query(Medicine).filter(Medicine.id == self.med_id).first().selling_price), new_price)
        finally:
            db.close()
