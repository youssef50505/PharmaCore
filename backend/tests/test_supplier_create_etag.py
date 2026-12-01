"""POST /api/suppliers returns the same row shape as PUT and the list (with the etag), so a client can edit
the new supplier with If-Match without reloading. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierCreateEtagTests(_Base):
    locals().update(_INHERITED)

    def test_create_returns_the_etag_the_list_shows_and_it_works_with_if_match(self):
        r = self.call("admin", "POST", "/api/suppliers", {"name_en": "Etag Co", "name_ar": "مورد إيتاج"})
        self.assertEqual(r.status_code, 200, r.text)
        created = r.json()
        listed = next(s for s in self.call("admin", "GET", "/api/suppliers").json() if s["id"] == created["id"])
        self.assertEqual(created["etag"], listed["etag"])
        ok = self.c.put(f"/api/suppliers/{created['id']}", json={"phone": "0100"}, headers={**self.h["admin"], "If-Match": created["etag"]})
        self.assertEqual(ok.status_code, 200, ok.text)
        stale = self.c.put(f"/api/suppliers/{created['id']}", json={"phone": "0111"}, headers={**self.h["admin"], "If-Match": created["etag"]})
        self.assertEqual(stale.status_code, 412, stale.text)
