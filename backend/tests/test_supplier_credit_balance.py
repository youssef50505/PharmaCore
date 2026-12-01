"""A return credit bigger than what we owe stays as credit with the supplier, is used on the next receipt,
is shown on the supplier, and comes back if the order it paid for is cancelled. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierCreditBalanceTests(_Base):
    locals().update(_INHERITED)

    def batch_id(self, sid, number):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.supplier_id == sid, MedicineBatch.batch_number == number).first().id
        finally:
            db.close()

    def credit(self, sid):
        r = self.call("admin", "GET", f"/api/suppliers/{sid}/statement")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def setup_credit(self, tag):
        """Owe 100 after a payment, then return goods worth 250: 100 applied, 150 carried forward."""
        sid = self.mk_supplier()
        a = self.mk_po(sid, qty=4, cost=25.0)
        self.assertEqual(self.receive(a, 4, batch=f"{tag}A").status_code, 200)
        b = self.mk_po(sid, qty=10, cost=25.0)
        self.assertEqual(self.receive(b, 10, batch=f"{tag}B").status_code, 200)
        self.assertEqual(self.pay({"supplier_id": sid, "amount": 250}).status_code, 200)
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns",
                      {"batch_id": self.batch_id(sid, f"{tag}B"), "quantity": 10, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["applied_to_balance"], out["unapplied_credit"], out["credit_available"]), (100.0, 150.0, 150.0))
        return sid

    def test_excess_credit_is_kept_and_shown(self):
        sid = self.setup_credit("K1")
        st = self.credit(sid)
        self.assertEqual((st["balance_due"], st["credit_available"]), (0.0, 150.0))

    def test_next_receipt_uses_the_credit(self):
        sid = self.setup_credit("K2")
        c = self.mk_po(sid, qty=4, cost=25.0)
        r = self.receive(c, 4, batch="K2C")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["credit_used"], 100.0)
        st = self.credit(sid)
        self.assertEqual((st["balance_due"], st["credit_available"]), (0.0, 50.0))
        notes = self.call("admin", "GET", f"/api/suppliers/{sid}/credit-notes").json()
        self.assertEqual(sum(n["unapplied_credit"] for n in notes), 50.0)

    def test_receipt_larger_than_credit_leaves_the_rest_owed(self):
        sid = self.setup_credit("K3")
        c = self.mk_po(sid, qty=10, cost=25.0)  # 250 against 150 credit
        r = self.receive(c, 10, batch="K3C")
        self.assertEqual(r.json()["credit_used"], 150.0)
        st = self.credit(sid)
        self.assertEqual((st["balance_due"], st["credit_available"]), (100.0, 0.0))

    def test_cancelling_the_order_gives_the_credit_back(self):
        sid = self.setup_credit("K4")
        c = self.mk_po(sid, qty=4, cost=25.0)
        self.receive(c, 4, batch="K4C")
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{c}/cancel").status_code, 200)
        st = self.credit(sid)
        self.assertEqual((st["balance_due"], st["credit_available"]), (0.0, 150.0))

    def test_no_credit_means_no_change(self):
        sid = self.mk_supplier()
        c = self.mk_po(sid, qty=4, cost=25.0)
        r = self.receive(c, 4, batch="K5C")
        self.assertEqual(r.json()["credit_used"], 0.0)
        st = self.credit(sid)
        self.assertEqual((st["balance_due"], st["credit_available"]), (100.0, 0.0))

    def test_second_return_cannot_exceed_remaining_stock(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=5, cost=10.0)
        self.assertEqual(self.receive(po, 5, batch="RR1").status_code, 200)
        bid = self.batch_id(sid, "RR1")
        body = {"batch_id": bid, "quantity": 3, "reason": "damaged"}
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/returns", body).status_code, 200)
        again = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", body)
        self.assertEqual((again.status_code, again.json()["code"]), (400, "batch_quantity_insufficient"))
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches").json()[0]["quantity"], 2)

    def test_reconciliation_names_the_unapplied_credit(self):
        before = self.call("admin", "GET", "/api/ledger/reconciliation").json()["payables"]
        self.setup_credit("K9")
        after = self.call("admin", "GET", "/api/ledger/reconciliation").json()["payables"]
        # the credit note books its full amount against 2000, the supplier balance only what was applied: the difference
        # moves by the unapplied 150 (shown as it is), and the figure beside it names that part and stays where it was
        self.assertEqual(round(after["unapplied_supplier_credit"] - before["unapplied_supplier_credit"], 2), 150.0)
        self.assertEqual(round(after["difference"] - before["difference"], 2), -150.0)
        self.assertEqual(after["difference_without_unapplied_credit"], before["difference_without_unapplied_credit"])
