"""A stock movement's cost says what it is per: the box price and the tablet cost, so quantity_change x cost is a value.

StockMovement.quantity_change is in tablets (#1204) while unit_cost was written per box by most writers and per tablet by
two of them (a strip sale, the loose-tablet leg of a disposal), so the same column meant two things and any report that
multiplied the two got 30x wrong. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 30      # 3 strips of 10
BOX_COST = 90  # EGP per box, so one tablet is 3


class MovementCostBasisTests(_Base):
    locals().update(_INHERITED)

    def med(self, tag, boxes, loose=0, branch=None):
        db = SessionLocal()
        try:
            br = branch or db.query(Branch).order_by(Branch.id).first().id
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=BOX_COST, selling_price=120, min_stock=1, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=br, batch_number="L-" + tag, expiry_date=clock.today() + timedelta(days=100),
                              quantity=boxes, initial_quantity=boxes, loose_units=loose, purchase_price=BOX_COST, selling_price=120, status="active")
            db.add(b)
            db.commit()
            return m.id, b.id, br
        finally:
            db.close()

    def moves(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(StockMovement).filter(StockMovement.batch_id == batch_id).order_by(StockMovement.id).all()
        finally:
            db.close()

    def history(self, med_id):
        r = self.call("admin", "GET", f"/api/medicines/{med_id}/history")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_whole_box_movement_carries_the_box_price_and_the_tablet_cost(self):
        med, batch, br = self.med("CB1", 0)
        r = self.call("admin", "POST", "/api/medicines/batches", {
            "medicine_id": med, "branch_id": br, "batch_number": "L-CB1B", "expiry_date": (clock.today() + timedelta(days=200)).isoformat(),
            "quantity": 2, "purchase_price": BOX_COST})
        self.assertEqual(r.status_code, 200, r.text)
        row = self.history(med)[0]
        self.assertEqual((row["quantity_change"], row["unit"]), (2 * PACK, "tablet"))
        self.assertEqual(row["unit_cost"], BOX_COST)             # per box, as the batch is priced
        self.assertEqual(row["unit_cost_unit"], "box")
        self.assertEqual(row["unit_cost_per_tablet"], 3.0)       # 90 / 30
        self.assertEqual(row["unit_cost_per_tablet_unit"], "tablet")
        self.assertEqual(row["value"], 180.0)                    # 60 tablets x 3, not 60 x 90

    def test_a_loose_tablet_movement_is_priced_per_tablet_too(self):
        med, batch, br = self.med("CB2", 0, loose=5)
        r = self.call("admin", "POST", f"/api/expirations/{batch}/action?action=dispose&reason=broken")
        self.assertEqual(r.status_code, 200, r.text)
        legs = [m for m in self.moves(batch) if m.quantity_change < 0]
        loose_leg = [m for m in legs if abs(m.quantity_change) < PACK][0]
        self.assertEqual(loose_leg.quantity_change, -5)
        self.assertEqual(loose_leg.unit_cost, BOX_COST)          # the same basis as every other row
        self.assertEqual(loose_leg.unit_cost_per_tablet, 3.0)
        row = [r for r in self.history(med) if r["quantity_change"] == -5][0]
        # a movement out is worth its tablets at cost, signed by direction
        self.assertEqual((row["unit_cost"], row["unit_cost_per_tablet"], row["value"]), (BOX_COST, 3.0, -15.0))

    def test_a_half_box_movement_is_valued_by_its_tablets(self):
        med, batch, br = self.med("CB3", 1)
        self.assertEqual(self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 100}).status_code, 200)
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": br, "payment_method": "cash", "amount_paid": 120, "items": [
            {"medicine_id": med, "quantity": 1, "unit": "strip"}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = [m for m in self.moves(batch) if m.movement_type == "sale"][0]
        self.assertEqual(sale.quantity_change, -10)              # one strip of 10 tablets out of a 30 pack
        self.assertEqual(sale.unit_cost, BOX_COST)
        self.assertEqual(sale.unit_cost_per_tablet, 3.0)
        row = [r for r in self.history(med) if r["movement_type"] == "sale"][0]
        self.assertEqual(row["value"], -30.0)                    # 10 tablets x 3 out, not a whole box

    def test_history_rows_written_before_the_basis_say_so(self):
        med, batch, br = self.med("CB4", 1)
        db = SessionLocal()
        try:
            db.add(StockMovement(medicine_id=med, batch_id=batch, branch_id=br, movement_type="purchase",
                                 quantity_change=PACK, units_per_box=PACK, unit_cost=BOX_COST, reason="old row"))
            db.commit()
        finally:
            db.close()
        rows = self.history(med)
        self.assertEqual(rows[0]["unit_cost_per_tablet"], 3.0)   # 90 / 30, from the row's own units_per_box


if __name__ == "__main__":
    import unittest
    unittest.main()
