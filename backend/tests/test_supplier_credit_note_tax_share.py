"""The purchase order's VAT follows the goods, in a fixed proportion of the quantity ordered.

Issue #1878. Two rules for one tax lived in the code: `ledger.py` charged the whole `po.tax_amount` on the first
receipt however little had arrived, while `_tax_share_of_return` gave back a share computed on `received_value` -
what had arrived so far. The same box, returned for the same reason, therefore carried a different amount of tax
depending on when the rest of the order landed.

Measured on `d641b5e1`: order 30 boxes x 100 = 3000 with 420 of tax. Receive 10, return 5 -> the note carried 210
of tax (42% of 500) instead of 70. Receive the other 20, return 5 -> 70, correct. Ten boxes back gave back 280 of
tax against the 140 that belongs to them, the supplier's balance came out 140 light, and 2100 closed on the wrong
side of the difference.

The rule these tests pin: the base is the quantity the supplier invoiced, never the quantity that has arrived.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cntax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cnt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SupplierCreditNote  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing.suppliers_service import credit_note_document_headers, credit_note_document_rows  # noqa: E402
from tests.support import login_headers  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()
ORDERED, UNIT_COST, ORDER_TAX = 30, 100, 420


class CreditNoteTaxShareTests(unittest.TestCase):
    """One order of 30 boxes at 100 with 420 of tax, received in parts, and boxes going back after each part."""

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

    def order(self):
        """A fresh supplier and one order: 30 boxes at 100, with 420 of input VAT on it."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Tax Share Co {self.n}",
                                                  "name_ar": f"مورد نصيب الضريبة {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": ORDER_TAX,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": ORDERED, "unit_cost": UNIT_COST}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item_id = next(p for p in rows if p["id"] == po["id"])["items"][0]["id"]
        return sid, po, item_id

    def receive(self, po, item_id, quantity, lot):
        r = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item_id, "quantity_received": quantity, "batch_number": lot, "expiry_date": EXPIRY}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            return db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == lot).first()[0]
        finally:
            db.close()

    def send_back(self, sid, batch_id, quantity):
        r = self.call("POST", f"/api/suppliers/{sid}/returns", {
            "batch_id": batch_id, "quantity": quantity, "reason": "damaged"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def note_tax(self, credit_number) -> float:
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(
                SupplierCreditNote.credit_number == credit_number).first()
            self.assertIsNotNone(note)
            return float(note.tax_amount or 0)
        finally:
            db.close()

    def balance(self, sid) -> float:
        rows = self.call("GET", "/api/suppliers?include_inactive=true").json()
        return float(next(s for s in rows if s["id"] == sid)["balance_due"])

    # --- the rule: the base is what was ordered ------------------------------------------------------------
    def test_each_return_of_five_boxes_gives_back_seventy_whichever_receipt_it_follows(self):
        """Receive 10, return 5, receive the other 20, return 5: 70 and 70, not 210 and 70."""
        sid, po, item_id = self.order()
        first = self.send_back(sid, self.receive(po, item_id, 10, f"TS-A-{po['id']}"), 5)
        self.assertAlmostEqual(self.note_tax(first["credit_number"]), 70.0, places=2,
                               msg="500 of 3000 ordered is a sixth of the order, so a sixth of its 420")
        second = self.send_back(sid, self.receive(po, item_id, 20, f"TS-B-{po['id']}"), 5)
        self.assertAlmostEqual(self.note_tax(second["credit_number"]), 70.0, places=2,
                               msg="the same box, the same reason, the same tax - the rest of the order arriving "
                                   "does not change what this box already carried")

    def test_the_same_returns_after_one_full_receipt_give_the_same_two_numbers(self):
        """All 30 arrive at once, then 5 + 5 go back: 70 and 70 again. The receipt pattern must not matter."""
        sid, po, item_id = self.order()
        batch_id = self.receive(po, item_id, 30, f"TS-FULL-{po['id']}")
        first = self.send_back(sid, batch_id, 5)
        second = self.send_back(sid, batch_id, 5)
        self.assertAlmostEqual(self.note_tax(first["credit_number"]), 70.0, places=2)
        self.assertAlmostEqual(self.note_tax(second["credit_number"]), 70.0, places=2)

    def test_a_half_received_order_carries_half_its_tax(self):
        """10 of 30 arrived: the payable is 1000 of goods plus 140 of tax, not 1000 plus the whole 420."""
        sid, po, item_id = self.order()
        self.receive(po, item_id, 10, f"TS-HALF-{po['id']}")
        self.assertAlmostEqual(self.balance(sid), 1140.0, places=2,
                               msg="VAT on goods that never came is not owed to anyone")

    def test_the_ledger_books_the_tax_of_the_goods_that_arrived(self):
        """2100 is debited with the tax of what was received: 140 on a third of the order, not 420."""
        _sid, po, item_id = self.order()
        self.receive(po, item_id, 10, f"TS-LEDGER-{po['id']}")
        day = clock.today()
        db = SessionLocal()
        try:
            entries = [e for e in journal(db, day - timedelta(days=1), day + timedelta(days=1))
                       if e["source"] == "purchases" and po["po_number"] in e["memo"]]
        finally:
            db.close()
        self.assertTrue(entries, "a receipt is a ledger event")
        lines = {a: (float(d), float(c)) for a, d, c in entries[0]["lines"]}
        self.assertEqual(lines.get("2100"), (140.0, 0.0), f"input VAT on a third of the order: {lines}")
        self.assertEqual(lines.get("2000"), (0.0, 1140.0), f"the payable is goods plus their tax: {lines}")

    def test_completing_the_order_loads_the_whole_tax_and_not_a_piaster_more(self):
        """10 then 20: the two receipts together carry exactly the order's 420."""
        sid, po, item_id = self.order()
        self.receive(po, item_id, 10, f"TS-C1-{po['id']}")
        self.receive(po, item_id, 20, f"TS-C2-{po['id']}")
        self.assertAlmostEqual(self.balance(sid), 3000.0 + 420.0, places=2)

    def test_a_big_return_first_does_not_use_up_the_tax_the_small_one_needs(self):
        """Return 20 then 10 on the 30-box order: 280 then 140.

        This is the ordering the cap could not survive: with the old base the first note took 210, and the 210 that
        was left decided the second figure instead of the rule. The numbers must come from the proportion, in this
        order and in the other one."""
        sid, po, item_id = self.order()
        batch_id = self.receive(po, item_id, 30, f"TS-BIG-{po['id']}")
        first = self.send_back(sid, batch_id, 20)
        second = self.send_back(sid, batch_id, 10)
        self.assertAlmostEqual(self.note_tax(first["credit_number"]), 280.0, places=2)
        self.assertAlmostEqual(self.note_tax(second["credit_number"]), 140.0, places=2)

    def test_the_reverse_order_gives_the_same_two_numbers(self):
        """10 then 20: 140 then 280. Same goods, same tax, whichever went back first."""
        sid, po, item_id = self.order()
        batch_id = self.receive(po, item_id, 30, f"TS-SMALL-{po['id']}")
        first = self.send_back(sid, batch_id, 10)
        second = self.send_back(sid, batch_id, 20)
        self.assertAlmostEqual(self.note_tax(first["credit_number"]), 140.0, places=2)
        self.assertAlmostEqual(self.note_tax(second["credit_number"]), 280.0, places=2)

    # --- the display: the printed note and the list --------------------------------------------------------
    def test_the_printed_note_has_a_vat_line_between_the_credit_and_the_applied_amount(self):
        """Credit 500 and applied 570 with no tax column reads as 570 of goods. The tax is its own column."""
        sid, po, item_id = self.order()
        ret = self.send_back(sid, self.receive(po, item_id, 10, f"TS-PDF-{po['id']}"), 5)
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(
                SupplierCreditNote.credit_number == ret["credit_number"]).first()
            med = db.get(Medicine, note.medicine_id) if note.medicine_id else None
            batch = db.get(MedicineBatch, note.batch_id) if note.batch_id else None
            note.medicine, note.batch = med, batch
            headers = credit_note_document_headers("en")
            rows = credit_note_document_rows(note, "en")
        finally:
            db.close()
        self.assertEqual(len(headers), 6, f"medicine, batch, quantity, credit, VAT, applied: {headers}")
        self.assertIn("VAT", headers, headers)
        self.assertEqual(headers.index("VAT") + 1, headers.index("Applied to balance"),
                         "the tax sits beside the amount it belongs to")
        self.assertEqual(len(rows[0]), len(headers), rows)
        self.assertEqual(rows[0][4], "70.00", f"the note's own tax: {rows}")
        self.assertEqual(rows[0][3], "500.00", rows)
        self.assertEqual(rows[0][5], "570.00", f"the credit and its tax are what was deducted: {rows}")

    def test_the_note_list_says_its_tax_and_does_not_report_negative_unapplied_credit(self):
        """500 of goods plus 70 of tax, all of it deducted: the list must say 70 and 0.00, never -70."""
        sid, po, item_id = self.order()
        ret = self.send_back(sid, self.receive(po, item_id, 10, f"TS-LIST-{po['id']}"), 5)
        listed = self.call("GET", f"/api/suppliers/{sid}/credit-notes").json()
        note = next(n for n in listed if n["credit_number"] == ret["credit_number"])
        self.assertAlmostEqual(float(note["tax_amount"]), 70.0, places=2, msg=note)
        self.assertAlmostEqual(float(note["amount"]), 500.0, places=2, msg=note)
        self.assertAlmostEqual(float(note["unapplied_credit"]), 0.0, places=2,
                               msg=f"the whole note was deducted, tax included: {note}")

    def test_the_return_response_reports_the_unapplied_credit_with_its_tax(self):
        """The response the counter sees is the same figure as the list, not 500 where 570 was deducted."""
        sid, po, item_id = self.order()
        ret = self.send_back(sid, self.receive(po, item_id, 10, f"TS-RESP-{po['id']}"), 5)
        self.assertAlmostEqual(float(ret["unapplied_credit"]), 0.0, places=2, msg=ret)


if __name__ == "__main__":
    unittest.main()
