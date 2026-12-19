"""A return to the supplier from the expiry screen carries the order's tax, like the suppliers screen does.

`POST /api/expirations/{id}/action?action=return_supplier` builds its credit note by hand and never asked the shared
rule for the tax share, so the note went out with `tax_amount = 0`: the pharmacy kept the input VAT on goods it gave
back, owed the supplier the tax it had already given back, and the VAT return counted tax that never stayed.

The suppliers screen (`/api/suppliers/{id}/returns`) had the rule right - `_tax_share_of_return` - so this is one
calculation living in one home with two callers, not a second copy of the arithmetic.

Measured here on a 10 x 100.00 order carrying 140.00 of tax: the receipt books 1000 goods + 140 tax = 1140 owed, and
the expiry-screen return must give back 1000 + 140 and leave 0.00 owed, 0.00 input VAT for those goods, and a credit
note that says 140.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expret_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'er.db').as_posix()}"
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


class ExpiryScreenReturnVatTests(unittest.TestCase):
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

    def _order_receive(self, received: int = 10, ordered: int = 10):
        """`ordered` boxes at 100.00 with 140.00 of tax on the order; `received` of them arrive in one batch."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Expiry Return Co {self.n}",
                                                   "name_ar": f"مورد صلاحية {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": 140,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": ordered, "unit_cost": 100}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item_id = next(p for p in rows if p["id"] == po["id"])["items"][0]["id"]
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item_id, "quantity_received": received, "batch_number": f"ER-{po['id']}",
            "expiry_date": EXPIRY}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == f"ER-{po['id']}").first()[0]
        finally:
            db.close()
        return sid, po, batch_id

    def _expire_return(self, batch_id: int):
        r = self.call("POST", f"/api/expirations/{batch_id}/action?action=return_supplier&reason=expired")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _balance(self, sid: int) -> float:
        rows = self.call("GET", "/api/suppliers?include_inactive=true").json()
        return float(next(s for s in rows if s["id"] == sid)["balance_due"])

    def _note(self, sid: int):
        db = SessionLocal()
        try:
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == sid).all()
            self.assertEqual(len(notes), 1, f"one credit note per return, not {len(notes)}")
            return notes[0]
        finally:
            db.close()

    def test_the_note_from_the_expiry_screen_carries_the_orders_tax(self):
        sid, _po, batch_id = self._order_receive()
        self._expire_return(batch_id)
        note = self._note(sid)
        self.assertAlmostEqual(float(note.amount), 1000.0, places=2, msg="the goods that went back, priced as bought")
        self.assertAlmostEqual(float(note.tax_amount or 0), 140.0, places=2,
                               msg="the whole order's tax went back with the whole order's goods")
        self.assertAlmostEqual(float(note.applied_amount or 0), 1140.0, places=2,
                               msg="what comes off the payable is the goods and their tax")

    def test_the_supplier_balance_comes_down_by_the_goods_and_the_tax(self):
        sid, _po, batch_id = self._order_receive()
        self.assertAlmostEqual(self._balance(sid), 1140.0, places=2, msg="1000 of goods plus 140 of tax owed")
        self._expire_return(batch_id)
        self.assertAlmostEqual(self._balance(sid), 0.0, places=2,
                               msg="the tax cannot stay owed after the goods went back")

    def test_the_vat_report_gives_the_input_tax_back(self):
        month = clock.today().isoformat()[:7]
        before = self.call("GET", f"/api/reports/vat?month={month}").json()
        sid, _po, batch_id = self._order_receive()
        self._expire_return(batch_id)
        after = self.call("GET", f"/api/reports/vat?month={month}").json()
        self.assertAlmostEqual(float(after["input_vat"] or 0) - float(before["input_vat"] or 0), 0.0, places=2,
                               msg="140 claimed on the receipt, 140 given back on the return: nothing stays claimed")
        self.assertAlmostEqual(float(after["net_vat_payable"] or 0) - float(before["net_vat_payable"] or 0), 0.0,
                               places=2, msg="a return that gives the tax back cannot move the net payable either")

    def test_the_ledger_books_the_expiry_return_against_the_receipt(self):
        sid, _po, batch_id = self._order_receive()
        ret = self._expire_return(batch_id)
        day = clock.today()
        db = SessionLocal()
        try:
            entries = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                       if e["source"] == "supplier_credit"]
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == sid).all()
        finally:
            db.close()
        mine = [e for e in entries if notes[0].credit_number in e["memo"]]
        self.assertTrue(mine, f"the expiry return is a ledger event like the receipt it reverses: {entries} {ret}")
        lines = {a: (float(d), float(c)) for a, d, c in mine[0]["lines"]}
        self.assertEqual(lines.get("2000"), (1140.0, 0.0), f"payable down by goods and tax: {lines}")
        self.assertEqual(lines.get("1200"), (0.0, 1000.0), f"inventory out at the goods value: {lines}")
        self.assertEqual(lines.get("2100"), (0.0, 140.0), f"the tax comes back off input VAT: {lines}")

    def test_a_batch_that_is_half_the_order_credits_its_own_share(self):
        """5 of 10 boxes arrived and all of them expired: the tax that belongs to those 5 is 70, not 140."""
        sid, _po, batch_id = self._order_receive(received=5, ordered=10)
        self.assertAlmostEqual(self._balance(sid), 570.0, places=2, msg="500 of goods plus 70 of tax owed")
        self._expire_return(batch_id)
        note = self._note(sid)
        self.assertAlmostEqual(float(note.amount), 500.0, places=2)
        self.assertAlmostEqual(float(note.tax_amount or 0), 70.0, places=2,
                               msg="half the order's tax for half the order's goods")
        self.assertAlmostEqual(self._balance(sid), 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
