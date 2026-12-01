"""A per-employee deny of the suppliers page also closes the supplier and purchase-order write APIs,
not only the menu entry. The deliberate owner-only money endpoints stay as they are.
Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SuppliersPageGateTests(_Base):
    locals().update(_INHERITED)

    def uid(self, username):
        db = SessionLocal()
        try:
            return db.query(User.id).filter(User.username == username).scalar()
        finally:
            db.close()

    def overrides(self, username, deny):
        r = self.call("admin", "PUT", f"/api/users/{self.uid(username)}/permissions", {"allow": [], "deny": deny})
        self.assertEqual(r.status_code, 200, r.text)

    def test_page_deny_closes_supplier_and_po_writes(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=1, cost=5.0)
        body = {"name_en": "Gate Supplier", "name_ar": "مورد البوابة"}
        po_body = {"supplier_id": sid, "branch_id": self.branch_id,
                   "items": [{"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 5.0}]}
        self.overrides("pharmacist", ["page:suppliers"])
        try:
            calls = [
                ("POST", "/api/suppliers", body),
                ("PUT", f"/api/suppliers/{sid}", body),
                ("POST", f"/api/suppliers/{sid}/deactivate", None),
                ("POST", f"/api/suppliers/{sid}/reactivate", None),
                ("GET", f"/api/suppliers/{sid}/returnable-batches", None),
                ("POST", "/api/purchases", po_body),
                ("POST", f"/api/purchases/{po_id}/cancel", None),
                ("GET", f"/api/suppliers/{sid}/prices", None),
                ("PUT", f"/api/suppliers/{sid}/prices", {"prices": []}),
                ("GET", f"/api/purchases/price-compare?medicine_id={self.med_id}", None),
            ]
            for method, path, payload in calls:
                r = self.call("pharmacist", method, path, payload)
                self.assertEqual((r.status_code, r.json().get("code")), (403, "page_forbidden"), (method, path, r.text))
            r = self.call("pharmacist", "POST", f"/api/purchases/{po_id}/receive", {"items": []})
            self.assertEqual((r.status_code, r.json().get("code")), (403, "page_forbidden"), r.text)
        finally:
            self.overrides("pharmacist", [])
        self.assertEqual(self.call("pharmacist", "POST", "/api/suppliers", body).status_code, 200)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/purchases/{po_id}/cancel").status_code, 200)
