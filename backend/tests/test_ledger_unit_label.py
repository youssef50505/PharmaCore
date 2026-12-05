"""A quantity is only meaningful with its unit, and the screen must take that unit from the API instead of guessing.

The ledger counts tablets (the smallest sellable unit) after the base-unit conversion, so a box sale of a medicine
packed 3 strips of 10 posts 30. Each payload that carries a quantity therefore declares `unit`, and these tests pin
the number and the label to each other: if a later change makes the ledger count boxes again, the number here moves
and the test fails before a screen can label 30 tablets as 30 boxes. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

NID = "29001011234567"


class LedgerUnitLabelTests(_Base):
    """Fresh database per class: the register and the movement list must hold exactly these medicines."""

    locals().update(_INHERITED)

    def packed_medicine(self, tag, controlled_class=""):
        """A medicine packed 3 strips of 10 (30 tablets a box) holding four boxes at the test branch."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10,
                         selling_price=30, min_stock=1, strips_per_box=3, tablets_per_strip=10,
                         controlled_class=controlled_class)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-1",
                                 expiry_date=clock.today() + timedelta(days=300), quantity=4, initial_quantity=4,
                                 purchase_price=10, selling_price=30, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def sell_a_box(self, med, controlled=False):
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": self.branch_id, "opening_cash": 100})
        body = {"branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": med, "quantity": 1, "unit": "box"}]}
        if controlled:
            body["controlled_dispensing"] = {str(med): {"prescription_no": "RX-1", "patient_name": "Mona",
                                                        "patient_national_id": NID, "prescriber_name": "Dr A"}}
        r = self.call("admin", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_box_sale_posts_thirty_tablets_and_the_ledger_says_which_unit(self):
        med = self.packed_medicine("UNIT-LEDGER1")
        self.sell_a_box(med)
        today = clock.today().isoformat()
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={med}&date_from={today}&date_to={today}")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["unit"], "tablet", "the ledger must declare the unit its quantities are in")
        self.assertEqual(body["rows"][0]["sold"], -30, "one box of 3 strips of 10 is 30 tablets, not one box")
        self.assertEqual(body["rows"][0]["closing"], -30)

    def test_the_movement_lists_declare_tablets_too(self):
        med = self.packed_medicine("UNIT-LEDGER2")
        self.sell_a_box(med)
        overview = self.call("admin", "GET", f"/api/inventory/overview?branch_id={self.branch_id}").json()
        mv = next(m for m in overview["movements"] if m["medicine_name_en"] == "UNIT-LEDGER2")
        self.assertEqual(mv["unit"], "tablet")
        self.assertEqual(mv["quantity_change"], -30)
        self.assertEqual(mv["units_per_box"], 30, "the row says what one box meant when it was posted")
        history = self.call("admin", "GET", f"/api/medicines/{med}/history").json()
        self.assertEqual(history[0]["unit"], "tablet")
        self.assertEqual(history[0]["quantity_change"], -30)

    def test_the_controlled_register_declares_tablets_for_its_quantity_and_balance(self):
        med = self.packed_medicine("UNIT-LEDGER3", controlled_class="narcotic")
        self.sell_a_box(med, controlled=True)
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}&branch_id={self.branch_id}")
        self.assertEqual(r.status_code, 200, r.text)
        entry = r.json()["entries"][-1]
        self.assertEqual(entry["unit"], "tablet")
        self.assertEqual(entry["quantity_change"], -30)
        self.assertEqual(entry["balance_after"], -30, "no opening movement on a batch made straight in the database")
