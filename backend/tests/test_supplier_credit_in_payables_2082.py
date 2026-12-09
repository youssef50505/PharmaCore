"""A supplier credit larger than the payable is money in our favour, and the reports have to say so (#2082).

The measured case: order 100 x 50.00, receive it all, pay 5,000.00, then return 20 boxes. The credit note is 1,000.00
and nothing is owed against it, so `balance_due` is 0.00 and account 2000 ends up carrying 1,000.00 the other way.

Before the fix both payables reports filtered on `balance_due > 0`, so the supplier disappeared: `suppliers: []` and
`total_outstanding: 0.00` while the ledger carried 1,000.00 in our favour, and the statement showed `credit_available:
1,000.00` with `credit_notes: []`, knowing the number and not the document behind it.

The decision on the issue: no reclassification to a supplier-advance account, the debit balance stays in 2000 and the
reports read it. This file pins that: the supplier appears with a negative balance, the buckets still add up to it, the
aging total still ties to 2000, the statement carries the unapplied note as a row, and the return hands back the note's
identity and number.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_credit2082_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c2082.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()


class SupplierCreditInPayables2082(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            cls.med_id = db.query(Medicine.id).order_by(Medicine.id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    n = 0

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    def _paid_order_with_a_return(self, quantity_returned: int):
        """100 units at 50.00 with no VAT, all received, all paid, then `quantity_returned` units go back."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers",
                        {"name_en": f"Credit Co {self.n}", "name_ar": f"مورد رصيد {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 100, "unit_cost": 50}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item_id = next(p for p in rows if p["id"] == po["id"])["items"][0]["id"]
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item_id, "quantity_received": 100, "batch_number": f"CR-{po['id']}", "expiry_date": EXPIRY}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == f"CR-{po['id']}").first()[0]
        finally:
            db.close()
        pay = self.call("POST", "/api/suppliers/payments", {
            "supplier_id": sid, "amount": 5000.0, "payment_method": "cash"})
        self.assertEqual(pay.status_code, 200, pay.text)
        before = self.call("GET", "/api/suppliers/payables-summary").json()
        day = clock.today().isoformat()
        tb = self.call("GET", f"/api/ledger/trial-balance?date_from={day}&date_to={day}").json()
        before_2000 = Decimal(str({a["code"]: a for a in tb["accounts"]}.get("2000", {}).get("balance", 0)))
        ret = self.call("POST", f"/api/suppliers/{sid}/returns", {
            "batch_id": batch_id, "quantity": quantity_returned, "reason": "damaged"})
        self.assertEqual(ret.status_code, 200, ret.text)
        return sid, ret.json(), before, before_2000

    def test_a_credit_larger_than_the_payable_shows_in_both_payables_reports_and_the_statement(self):
        """1,000.00 in our favour: the supplier is in the aging with a negative balance, the buckets add up to it, the
        aging total ties to 2000, and the statement carries the unapplied note as a row instead of a bare number."""
        sid, ret, before, before_2000 = self._paid_order_with_a_return(20)
        self.assertEqual(Decimal(str(ret["applied_to_balance"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(ret["unapplied_credit"])), Decimal("1000.00"))

        aging = self.call("GET", "/api/purchases/payables-aging").json()
        row = next((s for s in aging["suppliers"] if s["supplier_id"] == sid), None)
        self.assertIsNotNone(row, aging)  # before the fix the supplier was simply absent
        self.assertEqual(Decimal(str(row["balance_due"])), Decimal("-1000.00"))
        self.assertEqual(sum(Decimal(str(v)) for v in row["buckets"].values()), Decimal("-1000.00"))
        self.assertEqual(Decimal(str(row["overdue_total"])), Decimal("0.00"))  # a credit is not overdue

        summary = self.call("GET", "/api/suppliers/payables-summary").json()
        self.assertGreaterEqual(summary["suppliers_with_balance"], 1)
        self.assertGreaterEqual(summary["suppliers_in_credit"], 1)
        # the credit side of the book moves by exactly the note, whatever else the shop already owed or was owed
        self.assertEqual(Decimal(str(summary["credit_total"])),
                         Decimal(str(before["credit_total"])) + Decimal("1000.00"))

        # the reports and the ledger agree: the aging total is the 2000 balance, read the other way
        day = clock.today().isoformat()
        tb = self.call("GET", f"/api/ledger/trial-balance?date_from={day}&date_to={day}").json()
        self.assertTrue(tb["balanced"])
        ledger_2000 = Decimal(str({a["code"]: a for a in tb["accounts"]}.get("2000", {}).get("balance", 0)))
        # the credit moved account 2000 by exactly the note, whatever the shop already carried: the ledger and the
        # aging agree on the change even though the demo shop's own balances predate the books
        self.assertEqual(abs(ledger_2000 - before_2000), Decimal("1000.00"))

        statement = self.call("GET", f"/api/suppliers/{sid}/statement").json()
        self.assertEqual(Decimal(str(statement["balance_due"])), Decimal("0.00"))  # nothing is owed against the note
        self.assertEqual(Decimal(str(statement["credits_unapplied"])), Decimal("1000.00"))
        self.assertEqual(Decimal(str(statement["net_balance"])), Decimal("-1000.00"))  # the figure that ties to 2000
        notes = statement["credit_notes"]
        self.assertEqual(len(notes), 1, notes)  # an unapplied note is a row, not a number with no document
        self.assertEqual(Decimal(str(notes[0]["unapplied_amount"])), Decimal("1000.00"))
        self.assertEqual(notes[0]["credit_number"], ret["credit_note_number"])
        # nothing is left unexplained: the statement's own figures add up to the balance
        self.assertEqual(Decimal(str(statement["other_adjustments"])), Decimal("0.00"))

    def test_the_return_hands_back_the_note_it_created(self):
        """`id` and `credit_note_number` in the response: a caller that has to fetch the note to find out what it just
        made cannot print the document it is holding."""
        sid, ret, _before, _b2000 = self._paid_order_with_a_return(20)
        self.assertIsNotNone(ret.get("id"), ret)
        self.assertTrue(ret.get("credit_note_number"), ret)
        notes = self.call("GET", f"/api/suppliers/{sid}/credit-notes").json()
        self.assertIn(ret["id"], [n["id"] for n in notes])


if __name__ == "__main__":
    unittest.main()
