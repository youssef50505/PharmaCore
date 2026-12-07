"""A credit note for goods returned to the supplier carries its share of that purchase's input VAT.

The receipt books the tax: `ledger.py:213-226` debits 2100 with it and `purchases_service.py:649` adds it to what the
supplier is owed. The return books neither - the credit note is priced `quantity x purchase_price` with no tax, the
supplier balance keeps the tax, and the VAT report still counts it as input VAT paid. So the pharmacy pays VAT on
goods it gave back, and owes a supplier 70 more than it does.

The numbers the review measured on `bf8d0f92`: 10 boxes x 100 with 140 tax, 5 returned -> the report kept 140 as
input VAT (it has to be 70) and the supplier balance stayed 640 (it has to be 570).

This file is the fail-before: on the commit before the fix, the credit-note tax is absent, the balance is 640, the
report is 140, and the ledger has no entry for the return at all.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retvat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SupplierCreditNote  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()


class SupplierReturnVatTests(unittest.TestCase):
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

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    n = 0

    def _order_receive_return(self, quantity_returned: int = 0):
        """10 boxes at 100 with 140 tax, all received, then `quantity_returned` boxes go back to the supplier."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"VAT Return Co {self.n}", "name_ar": f"مورد ضريبة {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": 140,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 10, "unit_cost": 100}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item_id = next(p for p in rows if p["id"] == po["id"])["items"][0]["id"]
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item_id, "quantity_received": 10, "batch_number": f"VR-{po['id']}", "expiry_date": EXPIRY}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == f"VR-{po['id']}").first()[0]
        finally:
            db.close()
        if not quantity_returned:
            return sid, po, None
        ret = self.call("POST", f"/api/suppliers/{sid}/returns", {
            "batch_id": batch_id, "quantity": quantity_returned, "reason": "damaged"})
        self.assertEqual(ret.status_code, 200, ret.text)
        return sid, po, ret.json()

    def _balance(self, sid: int) -> float:
        rows = self.call("GET", "/api/suppliers?include_inactive=true").json()
        return float(next(s for s in rows if s["id"] == sid)["balance_due"])

    def test_the_balance_is_gross_before_any_return(self):
        """The starting point the review measured: 1000 of goods plus 140 of tax."""
        sid, _po, _ret = self._order_receive_return()
        self.assertAlmostEqual(self._balance(sid), 1140.0, places=2)

    def test_the_credit_note_carries_the_tax_share_of_the_returned_quantity(self):
        _sid, _po, ret = self._order_receive_return(5)
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.credit_number == ret["credit_number"]).first()
            self.assertIsNotNone(note)
            self.assertAlmostEqual(float(note.amount), 500.0, places=2, msg="half the goods, priced as before")
            tax = getattr(note, "tax_amount", None)
            self.assertAlmostEqual(float(tax or 0), 70.0, places=2,
                                   msg="half of the order's 140 tax belongs to the half that went back")
        finally:
            db.close()

    def test_the_supplier_balance_drops_by_the_goods_and_the_tax(self):
        sid, _po, _ret = self._order_receive_return(5)
        self.assertAlmostEqual(self._balance(sid), 570.0, places=2,
                               msg="1140 owed minus 500 of goods minus 70 of tax")

    def test_the_vat_report_does_not_count_tax_on_goods_that_came_back(self):
        # the report is a month total and every case here books into the same month, so this case measures what its
        # own order and its own return moved: 140 in, 70 back out
        month = clock.today().isoformat()[:7]
        before = float(self.call("GET", f"/api/reports/vat?month={month}").json()["input_vat"])
        _sid, _po, _ret = self._order_receive_return(5)
        after = float(self.call("GET", f"/api/reports/vat?month={month}").json()["input_vat"])
        self.assertAlmostEqual(after - before, 70.0, places=2,
                               msg="140 of tax on the order, half of it given back: the report keeps 70")

    def test_the_ledger_books_the_return_against_the_same_accounts_as_the_receipt(self):
        """Receipt: 1200 debit goods, 2100 debit tax, 2000 credit both. The return has to be the mirror."""
        _sid, po, _ret = self._order_receive_return(5)
        day = clock.today()
        db = SessionLocal()
        try:
            entries = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                       if e["source"] == "supplier_credit"]
        finally:
            db.close()
        mine = [e for e in entries if _ret["credit_number"] in e["memo"]]
        self.assertTrue(mine, f"a return to the supplier is a ledger event like the receipt it reverses: {entries}")
        lines = {a: (float(d), float(c)) for a, d, c in mine[0]["lines"]}
        self.assertEqual(lines.get("2000"), (500.0 + 70.0, 0.0), f"payable down by goods and tax: {lines}")
        self.assertEqual(lines.get("1200"), (0.0, 500.0), f"inventory out at the goods value: {lines}")
        self.assertEqual(lines.get("2100"), (0.0, 70.0), f"the tax comes back off input VAT: {lines}")


    def test_returning_more_than_was_received_is_refused(self):
        """Ten boxes arrived; eleven cannot go back, whatever the tax does."""
        sid, _po, _ret = self._order_receive_return(0)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).order_by(MedicineBatch.id.desc()).first()[0]
        finally:
            db.close()
        r = self.call("POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 11, "reason": "damaged"})
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        # the sentence the counter reads comes from the till's Arabic table, keyed by this code
        self.assertEqual(body.get("code"), "batch_quantity_insufficient", body)
        self.assertTrue(body.get("detail"), "a refusal the person at the counter can read")

    def test_the_tax_credited_never_exceeds_the_orders_tax_and_the_books_balance(self):
        """Two returns of five: 70 + 70 of tax, never more than the 140 the order booked, and every entry balances."""
        sid, po, _ret = self._order_receive_return(5)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).order_by(MedicineBatch.id.desc()).first()[0]
        finally:
            db.close()
        second = self.call("POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 5, "reason": "damaged"})
        self.assertEqual(second.status_code, 200, second.text)
        db = SessionLocal()
        try:
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.purchase_order_id == po["id"]).all()
            self.assertEqual(len(notes), 2, "one note per return, never a doubled one")
            self.assertAlmostEqual(sum(float(n.tax_amount or 0) for n in notes), 140.0, places=2,
                                   msg="the whole order's tax, and not a piaster more")
            day = clock.today()
            entries = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                       if e["source"] == "supplier_credit"]
            returns = [e for e in entries if e["memo"].startswith("Credit note")]
            self.assertGreaterEqual(len(returns), 2, "one entry per credit note")
            for e in returns:
                self.assertAlmostEqual(float(sum(d for _a, d, _c in e["lines"])), float(sum(c for _a, _d, c in e["lines"])), places=2,
                                       msg=f"every entry balances: {e}")
        finally:
            db.close()


    def test_a_full_return_leaves_no_input_vat_behind(self):
        """All ten boxes back: the tax the order booked is given back in full, so the month nets to zero - not below."""
        month = clock.today().isoformat()[:7]
        # The demo seed's own purchases may already sit in this month, so the month is not assumed empty here: what
        # this test is about is the movement the order and its return make. The empty-month answer - null and not
        # 0.00 - is pinned in tests/test_vat_input_not_recorded_2181.py, on a month the seed does not touch (#2181)
        before_raw = self.call("GET", f"/api/reports/vat?month={month}").json()["input_vat"]
        before = float(before_raw or 0.0)
        _sid, _po, _ret = self._order_receive_return(10)
        v = self.call("GET", f"/api/reports/vat?month={month}").json()
        self.assertAlmostEqual(float(v["input_vat"]) - before, 0.0, places=2,
                               msg="140 of tax on the order, all of it given back: nothing left to claim")
        self.assertTrue(v["input_vat_recorded"],
                        "the tax was entered on the order; a full return does not make it unentered")

    def test_a_return_in_one_branch_does_not_change_another_branchs_report(self):
        """A credit note belongs to the branch its batch came from, not to every branch's tax return."""
        month = clock.today().isoformat()[:7]
        other = 2 if self.branch_id != 2 else 3
        before = self.call("GET", f"/api/reports/vat?month={month}&branch_id={other}").json()["input_vat"]
        self._order_receive_return(5)
        after = self.call("GET", f"/api/reports/vat?month={month}&branch_id={other}").json()["input_vat"]
        # the other branch entered no purchases, so its report states null on both sides: a figure nobody entered is
        # not a zero, and this test is about it not moving either way (#2181)
        self.assertIsNone(before, "the other branch entered no purchases this month")
        self.assertIsNone(after, "another branch's return is not this branch's tax")

    def test_the_branch_books_add_up_to_the_shops(self):
        """Every branch's ledger summed must be the shop's ledger: one set of books, not two that disagree."""
        self._order_receive_return(5)
        day = clock.today()
        db = SessionLocal()
        try:
            shop = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                    if e["source"] == "supplier_credit"]
            per_branch = []
            for b in (1, 2, 3):
                per_branch.extend(e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1), b)
                                  if e["source"] == "supplier_credit")
        finally:
            db.close()

        def totals(entries):
            out = {"1200": [0.0, 0.0], "2000": [0.0, 0.0], "2100": [0.0, 0.0]}
            for e in entries:
                for acct, d, c in e["lines"]:
                    out.setdefault(acct, [0.0, 0.0])
                    out[acct][0] += float(d)
                    out[acct][1] += float(c)
            return out
        self.assertEqual(totals(per_branch), totals(shop),
                         "the branches together are the shop, on the return entry as on the rest")


if __name__ == "__main__":
    unittest.main()
