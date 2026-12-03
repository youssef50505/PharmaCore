"""Supplier statement: Total Purchased counts received goods only, so purchased - paid explains the balance due."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_purchases import PurchaseTests as _Base  # noqa: E402


class StatementPurchased(_Base):
    def test_total_purchased_is_received_value(self):
        sid = self.mk_supplier()
        self.mk_po(sid, 4, 15.0)                         # pending, ordered 60: bought nothing yet
        part = self.mk_po(sid, 10, 10.0)                 # ordered 100, 4 received = 40
        self.receive(part, 4, batch="SP1")
        gone = self.mk_po(sid, 2, 10.0)
        self.call("admin", "POST", f"/api/purchases/{gone}/cancel")
        r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "purchase_order_id": part, "amount": 15})
        self.assertEqual(r.status_code, 200, r.text)
        st = self.call("admin", "GET", f"/api/suppliers/{sid}/statement").json()
        self.assertEqual(st["total_purchased"], 40.0)
        self.assertEqual(st["total_paid"], 15.0)
        self.assertEqual(round(st["total_purchased"] - st["total_paid"], 2), st["balance_due"])


del _Base
