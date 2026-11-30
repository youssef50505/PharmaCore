"""Catalog and inventory inputs are bounded to their columns and to sane unit counts: too long or too large is a 422,
not a database error. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class CatalogInventoryBoundsTests(_Base):
    locals().update(_INHERITED)

    def new_med(self, **kw):
        body = {"name_en": "Bound Med", "name_ar": "دواء", "barcode": "BND-1", "purchase_price": 1, "selling_price": 2, **kw}
        return self.call("admin", "POST", "/api/medicines", body)

    def test_medicine_text_and_units_are_bounded(self):
        for kw in ({"name_en": "N" * 400}, {"name_ar": "ن" * 400}, {"barcode": "9" * 200}, {"brand_name": "b" * 300}, {"image_url": "u" * 600},
                   {"strength": "s" * 200}, {"initial_quantity": 10**12}, {"min_stock": 10**12}):
            r = self.new_med(**kw)
            self.assertEqual(r.status_code, 422, (list(kw)[0], r.status_code, r.text[:120]))
        ok = self.new_med(barcode="BND-OK")
        self.assertEqual(ok.status_code, 200, ok.text)
        r = self.call("admin", "PUT", f"/api/medicines/{ok.json()['id']}", {"name_en": "N" * 400})
        self.assertEqual(r.status_code, 422, r.text[:120])

    def test_stock_quantities_are_bounded(self):
        adj = {"medicine_id": self.med_id, "branch_id": self.branch_id, "movement_type": "damage", "quantity": 10**12}
        self.assertEqual(self.call("admin", "POST", "/api/inventory/adjust", adj).status_code, 422)
        self.assertEqual(self.call("admin", "POST", "/api/inventory/adjust", {**adj, "quantity": 1, "reason": "r" * 400}).status_code, 422)
        self.assertEqual(self.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": 1, "physical_quantity": 10**12}]).status_code, 422)
        tr = {"from_branch_id": 1, "to_branch_id": 2, "medicine_id": self.med_id, "quantity": 10**12}
        self.assertEqual(self.call("admin", "POST", "/api/transfers/ship", tr).status_code, 422)
