"""Finance summary for one branch counts the supplier payments that branch made, on-account ones included."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_purchases import PurchaseTests as _Base  # noqa: E402


class BranchSupplierPayments(_Base):
    def out(self, branch=None):
        q = "/api/finance/summary?days=7" + (f"&branch_id={branch}" if branch else "")
        return self.call("admin", "GET", q).json()["pnl"]["supplier_payments_out"]

    def test_on_account_payment_shows_in_the_branch_view(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, 10, 20.0)
        self.receive(po, 10, batch="FBS1")
        before_all, before_br = self.out(), self.out(self.branch_id)
        body = {"supplier_id": sid, "payment_method": "cash", "branch_id": self.branch_id}
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments", {**body, "amount": 50}).status_code, 200)
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments", {**body, "purchase_order_id": po, "amount": 30}).status_code, 200)
        self.assertAlmostEqual(self.out() - before_all, 80.0, places=2)
        self.assertAlmostEqual(self.out(self.branch_id) - before_br, 80.0, places=2)


del _Base
