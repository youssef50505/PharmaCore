"""POST /api/suppliers/payments: method, reference and notes match the column sizes. Oversized text is a 422
before anything is recorded (it was a database error on PostgreSQL). Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierPaymentBoundsTests(_Base):
    locals().update(_INHERITED)

    def owed_supplier(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=10.0)
        self.assertEqual(self.receive(po, 10, batch=f"PB{sid}").status_code, 200)
        return sid

    def test_oversized_text_is_422_and_record_nothing(self):
        sid = self.owed_supplier()
        for kw in ({"payment_method": "x" * 500}, {"payment_method": ""}, {"reference_no": "r" * 81}, {"notes": "n" * 256}):
            r = self.pay({"supplier_id": sid, "amount": 1, **kw})
            self.assertEqual(r.status_code, 422, (kw, r.status_code, r.text[:150]))
            self.assertEqual(r.json()["code"], "validation_error")
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sid}/payments").json(), [])
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sid}/statement").json()["balance_due"], 100.0)

    def test_max_length_text_is_accepted(self):
        sid = self.owed_supplier()
        for m in ("bank_transfer", "cash", "cheque", "instapay"):
            r = self.pay({"supplier_id": sid, "amount": 1, "payment_method": m, "reference_no": "r" * 80, "notes": "n" * 255})
            self.assertEqual(r.status_code, 200, (m, r.text[:150]))
        self.assertEqual(len(self.call("admin", "GET", f"/api/suppliers/{sid}/payments").json()), 4)
