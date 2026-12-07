"""The expiry screen's return-to-supplier must book the same money as the suppliers screen.

Both screens send goods back and both write a credit note, but only one of them priced the VAT share:
`suppliers_service.return_to_supplier` asks `_tax_share_of_return` and passes it to `_credit_note`
(`suppliers_service.py:298`), while `stock_service.py:830` built the note itself and left `tax_amount` at its
default of 0. The receipt books the tax on 2100 and adds it to the payable (`ledger.py`, `purchases_service.py`),
so the expiry path left the tax claimed as input VAT and the payable account short by it.

Measured on `dafe306` before this fix, order of 20 boxes x 50 = 1000 with 28 of tax, the whole batch returned from
the expiry screen: credit note amount 1000.00 tax 0.00, journal 2000 debit 1000.00 / 1200 credit 1000.00 and no
2100 line, trial balance 2000 = -28.00 and 2100 = 28.00, VAT report input_vat 28.00 with 0 credit notes and
net_vat_payable -28.00. The same goods through the suppliers screen: note tax 28.00, 2100 credit 28.00, all three
accounts 0.00, input_vat 0.00 with 1 note.

Every case measures the figures in the order they appear on paper: the note, the entry, the three accounts, the
report's input VAT, its credit-note count and its net payable. Nothing here asserts on a shared total without a
before/after delta, so the file does not depend on the order the tests run in.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expvat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ev.db').as_posix()}"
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
ACCOUNTS = ("1200", "2000", "2100")


class ExpiryReturnVatTests(unittest.TestCase):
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

    def _order_received(self, boxes: int = 10, cost: float = 100.0, tax: float = 140.0):
        """`boxes` at `cost` with `tax` on the supplier invoice, all of them received into one batch."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Expiry VAT Co {self.n}", "name_ar": f"مورد {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": tax,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": boxes, "unit_cost": cost}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item_id = next(p for p in rows if p["id"] == po["id"])["items"][0]["id"]
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item_id, "quantity_received": boxes, "batch_number": f"EV-{po['id']}", "expiry_date": EXPIRY}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == f"EV-{po['id']}").first()[0]
        finally:
            db.close()
        return sid, po, batch_id

    # -- the paper, read the way a reader reads it ------------------------------------------------
    def _trial(self):
        month = clock.today().isoformat()[:7]
        body = self.call("GET", f"/api/ledger/trial-balance?date_from={month}-01&date_to={month}-28").json()
        rows = body.get("accounts") or body.get("rows") or []
        return {str(r.get("code")): float(r.get("balance") or 0) for r in rows if str(r.get("code")) in ACCOUNTS}

    def _vat(self):
        month = clock.today().isoformat()[:7]
        return self.call("GET", f"/api/reports/vat?month={month}").json()

    def _balance(self, sid: int) -> float:
        rows = self.call("GET", "/api/suppliers?include_inactive=true").json()
        return float(next(s for s in rows if s["id"] == sid)["balance_due"])

    def _note_for(self, po_id: int):
        db = SessionLocal()
        try:
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.purchase_order_id == po_id).all()
            return [(float(n.amount), float(n.tax_amount or 0), float(n.applied_amount or 0)) for n in notes]
        finally:
            db.close()

    def _entries(self, credit_number: str):
        day = clock.today()
        db = SessionLocal()
        try:
            rows = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                    if e["source"] == "supplier_credit" and credit_number in e["memo"]]
        finally:
            db.close()
        return {a: (float(d), float(c)) for a, d, c in rows[0]["lines"]} if rows else {}

    # -- the defect ------------------------------------------------------------------------------
    def test_the_expiry_screen_books_the_tax_of_the_goods_that_went_back(self):
        """Ten boxes at 100 with 140 of tax, all of them back from the expiry screen: the note carries 140."""
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        self.assertAlmostEqual(self._balance(sid), 1140.0, places=2, msg="goods 1000 plus tax 140")

        ret = self.call("POST", f"/api/expirations/{batch_id}/action?action=return_supplier&reason=expired")
        self.assertEqual(ret.status_code, 200, ret.text)

        notes = self._note_for(po["id"])
        self.assertEqual(len(notes), 1, f"one credit note for one return: {notes}")
        amount, tax, applied = notes[0]
        self.assertAlmostEqual(amount, 1000.0, places=2, msg="the goods, priced as before")
        self.assertAlmostEqual(tax, 140.0, places=2,
                               msg="the order's whole tax belongs to the goods that all went back")
        self.assertAlmostEqual(applied, 1140.0, places=2,
                               msg="what came off the payable is the goods and their tax")
        self.assertAlmostEqual(self._balance(sid), 0.0, places=2, msg="nothing owed after the goods went back")

    def test_the_entry_mirrors_the_receipt_on_all_three_accounts(self):
        """Receipt: 1200 debit goods, 2100 debit tax, 2000 credit both. The expiry return is the mirror."""
        start = self._trial()
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        before = self._trial()
        # the receipt itself, as a delta so the file does not care what earlier cases left behind
        self.assertAlmostEqual(before.get("1200", 0.0) - start.get("1200", 0.0), 1000.0, places=2, msg=f"{start} -> {before}")
        self.assertAlmostEqual(before.get("2100", 0.0) - start.get("2100", 0.0), 140.0, places=2, msg="the receipt booked the tax")
        self.assertAlmostEqual(before.get("2000", 0.0) - start.get("2000", 0.0), -1140.0, places=2, msg="goods and tax owed")
        ret = self.call("POST", f"/api/expirations/{batch_id}/action?action=return_supplier&reason=expired")
        self.assertEqual(ret.status_code, 200, ret.text)
        after = self._trial()

        credit_number = f"CN-{clock.today().year}-"
        db = SessionLocal()
        try:
            note = (db.query(SupplierCreditNote).filter(SupplierCreditNote.purchase_order_id == po["id"]).first())
            credit_number = note.credit_number
        finally:
            db.close()
        lines = self._entries(credit_number)
        self.assertEqual(lines.get("1200"), (0.0, 1000.0), f"inventory out at the goods value: {lines}")
        self.assertEqual(lines.get("2100"), (0.0, 140.0), f"the tax comes back off input VAT: {lines}")
        self.assertEqual(lines.get("2000"), (1140.0, 0.0), f"payable down by goods and tax: {lines}")
        for acct in ACCOUNTS:
            self.assertAlmostEqual(after.get(acct, 0.0), start.get(acct, 0.0), places=2,
                                   msg=f"account {acct} is back where it was before this order: {start} -> {after}")

    def test_the_vat_report_stops_claiming_the_tax_of_goods_that_went_back(self):
        """input_vat, the credit-note count and the net payable: the three figures the return moves."""
        before = self._vat()
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        mid = self._vat()
        self.assertAlmostEqual(float(mid["input_vat"] or 0) - float(before["input_vat"] or 0), 140.0, places=2,
                               msg="the receipt put 140 into the month")
        ret = self.call("POST", f"/api/expirations/{batch_id}/action?action=return_supplier&reason=expired")
        self.assertEqual(ret.status_code, 200, ret.text)
        after = self._vat()
        self.assertAlmostEqual(float(after["input_vat"] or 0) - float(before["input_vat"] or 0), 0.0, places=2,
                               msg="the tax of goods that came back is not input VAT any more")
        self.assertEqual(int(after["supplier_credit_notes"]) - int(before["supplier_credit_notes"]), 1,
                         "the paper names the note it took the tax back with")
        self.assertAlmostEqual(float(after["net_vat_payable"] or 0) - float(before["net_vat_payable"] or 0), 0.0,
                               places=2, msg="nothing left to pay on goods that went back")

    # -- the boundary the share has to survive ---------------------------------------------------
    def test_half_returned_then_the_rest_expires_splits_the_tax_by_quantity(self):
        """Five back through the suppliers screen, five through the expiry screen: 70 + 70, never 140 twice."""
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        first = self.call("POST", f"/api/suppliers/{sid}/returns", {
            "batch_id": batch_id, "quantity": 5, "reason": "recall"})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertAlmostEqual(self._note_for(po["id"])[0][1], 70.0, places=2, msg="half the goods, half the tax")

        second = self.call("POST", f"/api/expirations/{batch_id}/action?action=return_supplier&reason=expired")
        self.assertEqual(second.status_code, 200, second.text)
        notes = self._note_for(po["id"])
        self.assertEqual(len(notes), 2, f"one note per return: {notes}")
        self.assertAlmostEqual(notes[1][0], 500.0, places=2, msg="the five boxes that expired")
        self.assertAlmostEqual(notes[1][1], 70.0, places=2,
                               msg="the second half carries the other half of the tax, not the whole of it")
        self.assertAlmostEqual(sum(n[1] for n in notes), 140.0, places=2,
                               msg="the order's tax, given back once")
        self.assertAlmostEqual(self._balance(sid), 0.0, places=2, msg="1140 owed, 1140 credited")

    def test_both_screens_charge_the_same_tax_per_box(self):
        """The rule lives in one place: a box carries the same tax whichever screen sends it back.

        Two identical orders of ten boxes at 100 with 140 of tax. Five boxes go back through the suppliers screen
        (70.00 of tax, 14.00 a box); the other order's whole batch goes back through the expiry screen (140.00, the
        order's whole tax). Same rule, same per-box share - if the two paths ever drift apart again, this says so.
        """
        sid_a, po_a, batch_a = self._order_received(10, 100.0, 140.0)
        sid_b, po_b, batch_b = self._order_received(10, 100.0, 140.0)
        first = self.call("POST", f"/api/suppliers/{sid_a}/returns", {
            "batch_id": batch_a, "quantity": 5, "reason": "recall"})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.call("POST", f"/api/expirations/{batch_b}/action?action=return_supplier&reason=expired")
        self.assertEqual(second.status_code, 200, second.text)

        suppliers_note = self._note_for(po_a["id"])[0]      # 5 boxes
        expiry_note = self._note_for(po_b["id"])[0]         # 10 boxes
        self.assertAlmostEqual(suppliers_note[1], 70.0, places=2, msg=f"five of ten: {suppliers_note}")
        self.assertAlmostEqual(expiry_note[1], 140.0, places=2, msg=f"all ten: {expiry_note}")
        self.assertAlmostEqual(suppliers_note[1] / 5, expiry_note[1] / 10, places=2,
                               msg=f"the same box carries the same tax on both screens: {suppliers_note} vs {expiry_note}")

    def test_the_suppliers_screen_books_the_same_figures_as_before(self):
        """The fix must not move the screen that already did this right: five of ten, 500 goods and 70 tax."""
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        ret = self.call("POST", f"/api/suppliers/{sid}/returns", {
            "batch_id": batch_id, "quantity": 5, "reason": "damaged"})
        self.assertEqual(ret.status_code, 200, ret.text)
        amount, tax, applied = self._note_for(po["id"])[0]
        self.assertAlmostEqual(amount, 500.0, places=2)
        self.assertAlmostEqual(tax, 70.0, places=2)
        self.assertAlmostEqual(applied, 570.0, places=2, msg="500 of goods plus 70 of tax off the payable")
        self.assertAlmostEqual(self._balance(sid), 570.0, places=2)

    def test_a_disposal_books_no_credit_note_and_no_tax_back(self):
        """A destroyed batch is a loss, not a credit from the supplier: no note, no input VAT coming back."""
        before = self._vat()
        sid, po, batch_id = self._order_received(10, 100.0, 140.0)
        mid = self._vat()
        ret = self.call("POST", f"/api/expirations/{batch_id}/action?action=dispose&reason=broken")
        self.assertEqual(ret.status_code, 200, ret.text)
        after = self._vat()
        self.assertEqual(self._note_for(po["id"]), [], "nothing comes back from the supplier for destroyed goods")
        self.assertAlmostEqual(float(after["input_vat"] or 0) - float(mid["input_vat"] or 0), 0.0, places=2,
                               msg="the tax of destroyed goods was paid and stays paid")
        self.assertGreater(float(mid["input_vat"] or 0) - float(before["input_vat"] or 0), 0.0)


if __name__ == "__main__":
    unittest.main()
