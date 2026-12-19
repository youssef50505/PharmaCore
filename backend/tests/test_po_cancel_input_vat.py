"""Cancelling a received order with supplier VAT takes the VAT off the payable too (it was added on receipt)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_purchases import PurchaseTests as _Base  # noqa: E402


class PoCancelInputVat(_Base):
    def _po(self, sid, tax):
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "tax_amount": tax,
                      "items": [{"medicine_id": self.med_id, "quantity_ordered": 4, "unit_cost": 25.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_cancel_reverses_goods_and_vat(self):
        sid = self.mk_supplier()
        po = self._po(sid, 14.0)
        self.assertEqual(self.receive(po, 4, batch="CVAT1").status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 114.0)
        r = self.call("admin", "POST", f"/api/purchases/{po}/cancel")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tax_reversed"], 14.0)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)

    def test_cancel_of_pending_order_has_no_vat_to_reverse(self):
        sid = self.mk_supplier()
        po = self._po(sid, 14.0)
        r = self.call("admin", "POST", f"/api/purchases/{po}/cancel")
        self.assertEqual(r.json()["tax_reversed"], 0.0)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)

    def test_partial_receipt_cancel_reverses_vat_once(self):
        sid = self.mk_supplier()
        po = self._po(sid, 14.0)
        self.assertEqual(self.receive(po, 2, batch="CVAT2").status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 57.0)   # 50 goods + 7 VAT: 2 of 4 boxes carry half of 14
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po}/cancel").status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)


del _Base
