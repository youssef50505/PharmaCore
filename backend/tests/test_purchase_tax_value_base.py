"""A purchase order's VAT splits by the value of the goods, not by how many units they are.

#1890 made the tax follow the goods, but measured the split in quantities: `tax x received quantity / ordered
quantity`. On an order of one line the two are the same number. On the order a pharmacy actually places - a cheap
item beside an expensive one - they are not, and the tax that reaches the VAT return is wrong.

The case, hand-computed: one unit at 100.00 and one at 900.00, with the invoice's 100.00 of tax on 1000.00 of net
goods - a 10% invoice. Only the 100.00 line arrives. Its share of the invoice is a tenth of the value, so its VAT
is 10.00 and the supplier is owed 110.00. Measured on #1890's base the same delivery books 50.00 of input VAT -
half the invoice's tax, because one of the two units arrived - and owes the supplier 150.00: 40.00 of VAT on goods
that never came, on a figure that goes into a monthly tax return.

The receipt and the return already had to agree; a return gives back `tax x returned value / order value`. This is
the receipt asked on that same base, so the box that comes in and the box that goes back carry the same tax.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_valtax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, SupplierCreditNote  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()
ORDER_TAX = 100.0  # 10% of the 1000.00 the two lines are worth


class PurchaseTaxValueBaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            cls.meds = [m[0] for m in db.query(Medicine.id).order_by(Medicine.id).limit(2).all()]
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

    def _order(self):
        """One unit at 100.00 and one at 900.00, with 100.00 of tax on the invoice: a 10% invoice."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Two Lines Co {self.n}", "name_ar": f"مورد سطرين {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": ORDER_TAX,
            "items": [{"medicine_id": self.meds[0], "quantity_ordered": 1, "unit_cost": 100.0},
                      {"medicine_id": self.meds[1], "quantity_ordered": 1, "unit_cost": 900.0}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        items = next(p for p in rows if p["id"] == po["id"])["items"]
        cheap = min(items, key=lambda i: i["unit_cost"])
        return sid, po, cheap

    def _receive(self, po, item, units=1, lot=None):
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item["id"], "quantity_received": units, "batch_number": lot or f"VT-{po['id']}-{item['id']}",
            "expiry_date": EXPIRY}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        return rec

    def _balance(self, sid):
        rows = self.call("GET", "/api/suppliers?include_inactive=true").json()
        return float(next(s for s in rows if s["id"] == sid)["balance_due"])

    def _tax_2100(self, po_number):
        day = clock.today()
        db = SessionLocal()
        try:
            entries = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                       if e["source"] == "purchases" and po_number in e["memo"]]
        finally:
            db.close()
        self.assertTrue(entries, "a receipt is a ledger event")
        lines = {a: (float(d), float(c)) for a, d, c in entries[0]["lines"]}
        return lines

    def test_the_cheap_line_alone_carries_the_tax_of_its_own_value(self):
        """100.00 of a 1000.00 invoice carries a tenth of its 100.00 tax: 10.00, not half of it."""
        sid, po, cheap = self._order()
        self._receive(po, cheap)
        lines = self._tax_2100(po["po_number"])
        self.assertEqual(lines.get("2100"), (10.0, 0.0), f"input VAT on 100.00 of a 10% invoice: {lines}")
        self.assertEqual(lines.get("2000"), (0.0, 110.0), f"the payable is goods plus their own tax: {lines}")
        self.assertAlmostEqual(self._balance(sid), 110.0, places=2,
                               msg="40.00 of VAT on goods that never came is not owed to anyone")

    def test_the_whole_order_carries_its_whole_tax(self):
        """Both lines arrive: the invoice's 100.00, and 1100.00 owed."""
        sid, po, cheap = self._order()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        dear = next(i for i in next(p for p in rows if p["id"] == po["id"])["items"] if i["id"] != cheap["id"])
        self._receive(po, cheap)
        self._receive(po, dear)
        self.assertAlmostEqual(self._balance(sid), 1100.0, places=2,
                               msg="1000.00 of goods + the whole 100.00: the two receipts together load it once")

    def test_the_box_that_comes_in_and_the_box_that_goes_back_carry_the_same_tax(self):
        """Receive both, send the 100.00 line back: the note gives back 10.00, the tax that line brought."""
        sid, po, cheap = self._order()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        dear = next(i for i in next(p for p in rows if p["id"] == po["id"])["items"] if i["id"] != cheap["id"])
        self._receive(po, cheap)
        self._receive(po, dear)
        db = SessionLocal()
        try:
            from app.models import MedicineBatch
            batch_id = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == f"VT-{po['id']}-{cheap['id']}").first()[0]
        finally:
            db.close()
        ret = self.call("POST", f"/api/suppliers/{sid}/returns", {"batch_id": batch_id, "quantity": 1, "reason": "damaged"})
        self.assertEqual(ret.status_code, 200, ret.text)
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.credit_number == ret.json()["credit_number"]).first()
            tax = float(note.tax_amount or 0)
        finally:
            db.close()
        self.assertAlmostEqual(tax, 10.0, places=2,
                               msg="the same 100.00 line that brought 10.00 of tax gives back 10.00")
        self.assertAlmostEqual(float(ret.json()["unapplied_credit"]), 0.0, places=2)


    def _order_lines(self):
        """10 boxes at 200.00 and 10 at 100.00, with 420.00 of VAT on the order: a 14% invoice."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Box Lines Co {self.n}", "name_ar": f"مورد كراتين {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": 420.0,
            "items": [{"medicine_id": self.meds[0], "quantity_ordered": 10, "unit_cost": 200.0},
                      {"medicine_id": self.meds[1], "quantity_ordered": 10, "unit_cost": 100.0}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        items = next(p for p in rows if p["id"] == po["id"])["items"]
        cheap = min(items, key=lambda i: i["unit_cost"])
        return sid, po, cheap

    def test_a_line_that_arrives_and_goes_back_leaves_nothing_on_the_supplier(self):
        """#1932: 10 boxes at 200.00 and 10 at 100.00, 420.00 of VAT on the order. Receive all of the cheap line, then
        send all of it back. No box of that line is left, so nothing of it may be left on the supplier's balance: the
        receipt books the line's value share of the VAT (140.00) and the credit note gives back the same 140.00. A
        quantity split on the receipt and a value split on the note left 70.00 behind with no goods and no line."""
        sid, po, cheap = self._order_lines()
        self._receive(po, cheap, units=10)
        self.assertAlmostEqual(self._balance(sid), 1140.0, places=2,
                               msg="1000.00 of goods plus that line's own 140.00 of VAT")
        db = SessionLocal()
        try:
            from app.models import MedicineBatch
            batch_id = db.query(MedicineBatch.id).filter(
                MedicineBatch.batch_number == f"VT-{po['id']}-{cheap['id']}").first()[0]
        finally:
            db.close()
        ret = self.call("POST", f"/api/suppliers/{sid}/returns",
                        {"batch_id": batch_id, "quantity": 10, "reason": "damaged"})
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertAlmostEqual(self._balance(sid), 0.0, places=2,
                               msg="the whole line came in and went back: nothing is owed on it")


if __name__ == "__main__":
    unittest.main()
