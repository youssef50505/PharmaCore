"""return_to_supplier takes row locks on the supplier and the batch it reads before it changes them, so two
concurrent returns cannot both pass the quantity check or overwrite each other's balance (SQLite ignores
FOR UPDATE, so this records which rows are locked). Isolated temporary SQLite database."""
import sys
from pathlib import Path

from sqlalchemy.orm import Query

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierReturnRowLockTests(_Base):
    locals().update(_INHERITED)

    def test_return_locks_supplier_and_batch_rows(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=10.0)
        self.assertEqual(self.receive(po, 10, batch=f"RL{sid}").status_code, 200)
        batch_id = self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches").json()[0]["batch_id"]
        locked = []
        real = Query.with_for_update

        def spy(self_q, *a, **kw):
            locked.extend(d["entity"].__name__ for d in self_q.column_descriptions if d.get("entity") is not None)
            return real(self_q, *a, **kw)

        Query.with_for_update = spy
        try:
            r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 4, "reason": "lock check"})
        finally:
            Query.with_for_update = real
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Supplier", locked)
        self.assertIn("MedicineBatch", locked)
        self.assertEqual(r.json()["amount"], 40.0)
        self.assertEqual(r.json()["new_balance_due"], 60.0)
