"""Purchase order approval limit: an order above the owner's po_approval_limit placed by a non-admin waits for an
admin before goods can be received. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import EXPIRY  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class PoApprovalTests(_Base):
    locals().update(_INHERITED)

    def limit(self, v):
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"po_approval_limit": str(v)}})
        self.assertEqual(r.status_code, 200, r.text)

    def po(self, role, qty, cost=10):
        sup = self.mk_supplier()
        r = self.call(role, "POST", "/api/purchases", {"supplier_id": sup, "branch_id": self.branch_id,
                      "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def receive(self, role, po_id):
        po = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po_id)
        it = po["items"][0]
        return self.call(role, "POST", f"/api/purchases/{po_id}/receive", {"items": [
            {"item_id": it["id"], "quantity_received": it["quantity_ordered"], "batch_number": f"AP{po_id}", "expiry_date": EXPIRY}]})

    def test_no_limit_means_no_approval_step(self):
        self.limit(0)
        self.assertEqual(self.po("pharmacist", 1000)["approval_status"], "approved")

    def test_over_limit_waits_then_admin_approves(self):
        self.limit(100)
        made = self.po("pharmacist", 20)  # 200 > 100
        self.assertEqual(made["approval_status"], "awaiting_approval")
        r = self.receive("pharmacist", made["id"])
        self.assertEqual((r.status_code, r.json()["code"]), (400, "po_awaiting_approval"))
        self.assertEqual(self.call("pharmacist", "POST", f"/api/purchases/{made['id']}/approve").status_code, 403)
        ok = self.call("admin", "POST", f"/api/purchases/{made['id']}/approve")
        self.assertEqual((ok.status_code, ok.json()["approval_status"]), (200, "approved"))
        again = self.call("admin", "POST", f"/api/purchases/{made['id']}/approve")
        self.assertEqual((again.status_code, again.json()["code"]), (400, "po_not_awaiting_approval"))
        self.assertEqual(self.receive("pharmacist", made["id"]).status_code, 200)
        listed = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == made["id"])
        self.assertEqual(listed["approval_status"], "approved")

    def test_under_limit_and_admin_orders_are_not_held(self):
        self.limit(100)
        self.assertEqual(self.po("pharmacist", 5)["approval_status"], "approved")  # 50
        self.assertEqual(self.po("admin", 50)["approval_status"], "approved")  # 500 but admin
        self.limit(0)

    def test_limit_setting_is_validated(self):
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"po_approval_limit": "abc"}})
        self.assertEqual(r.status_code, 422)
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"po_approval_limit": "-5"}})
        self.assertEqual(r.status_code, 422)
