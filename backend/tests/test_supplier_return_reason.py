"""POST /api/suppliers/{id}/returns: a reason made only of spaces is refused (422) like an empty one, and a
real reason is trimmed on the credit note. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierReturnReasonTests(_Base):
    locals().update(_INHERITED)

    def test_blank_reason_is_422_and_trimmed_reason_is_kept(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=10.0)
        self.assertEqual(self.receive(po, 10, batch=f"RR{sid}").status_code, 200)
        batch_id = self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches").json()[0]["batch_id"]
        for reason in ("   ", "\t\n"):
            r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 1, "reason": reason})
            self.assertEqual(r.status_code, 422, (reason, r.status_code, r.text[:150]))
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sid}/credit-notes").json(), [])
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 1, "reason": "  damaged  "})
        self.assertEqual(r.status_code, 200, r.text)
        notes = self.call("admin", "GET", f"/api/suppliers/{sid}/credit-notes").json()
        self.assertEqual([n["reason"] for n in notes], ["damaged"])
