"""PUT /api/suppliers/{id}: an explicit null is a clean 422 and changes nothing (it used to answer a
misleading 409 for a name and silently store null in payment terms, phone and the other text fields).
Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierUpdateNullTests(_Base):
    locals().update(_INHERITED)

    def test_explicit_null_is_422_and_changes_nothing(self):
        sid = self.mk_supplier()
        before = self.call("admin", "GET", "/api/suppliers").json()
        row = next(s for s in before if s["id"] == sid)
        for field in ("name_en", "name_ar", "payment_terms", "phone", "contact_person", "email", "address", "tax_id"):
            r = self.call("admin", "PUT", f"/api/suppliers/{sid}", {field: None})
            self.assertEqual(r.status_code, 422, (field, r.status_code, r.text[:150]))
            self.assertEqual(r.json()["code"], "validation_error")
        after = next(s for s in self.call("admin", "GET", "/api/suppliers").json() if s["id"] == sid)
        self.assertEqual(after, row)

    def test_leaving_a_field_out_still_updates_only_the_sent_ones(self):
        sid = self.mk_supplier()
        r = self.call("admin", "PUT", f"/api/suppliers/{sid}", {"phone": "0100"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["phone"], "0100")
        self.assertEqual(r.json()["payment_terms"], "Net 30")
