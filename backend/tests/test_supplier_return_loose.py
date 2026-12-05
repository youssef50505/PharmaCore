"""A supplier lot whose boxes are gone but whose opened tablets are still on the shelf can be seen and returned.

The return dialog listed batches with `quantity > 0` only, and the return took whole boxes only, so a lot left as
loose tablets (quantity 0, loose_units 25) was invisible and unreturnable: 25 tablets that belong to the supplier
stayed on our shelf and turned into a write-off at the end of the year. The return now takes its unit (box or
tablet), prices a tablet at the box price over the pack, and the credit note says which unit it counted.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, clock  # noqa: E402
from app.models import Medicine, MedicineBatch, StockMovement, SupplierCreditNote  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 30  # 3 strips of 10
BOX_PRICE = 30.0  # one tablet is 1.00


class SupplierReturnLooseTests(_Base):
    locals().update(_INHERITED)

    def mk_med(self, tag):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=BOX_PRICE, selling_price=60, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.commit()
            return m.id
        finally:
            db.close()

    def batch_of(self, sid, med_id, batch_number):
        db = SessionLocal()
        try:
            return (db.query(MedicineBatch)
                    .filter(MedicineBatch.supplier_id == sid, MedicineBatch.medicine_id == med_id,
                            MedicineBatch.batch_number == batch_number).one())
        finally:
            db.close()

    def lots(self, sid):
        r = self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def open_box(self, sid, med_id, batch_number, tablets=5, boxes=1):
        """Receive whole boxes, then sell a few tablets: a box opens and the rest sits as loose tablets."""
        po = self.mk_po_for(sid, med_id, boxes, BOX_PRICE)
        self.assertEqual(self.receive(po, boxes, batch=batch_number).status_code, 200)
        self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 500})
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": self.branch_id, "payment_method": "cash",
                                                       "amount_paid": 200,
                                                       "items": [{"medicine_id": med_id, "quantity": tablets,
                                                                  "unit": "tablet"}]})
        self.assertEqual(r.status_code, 200, r.text)

    def mk_po_for(self, sid, med_id, qty, cost):
        r = self.call("admin", "POST", "/api/purchases",
                      {"supplier_id": sid, "branch_id": self.branch_id,
                       "items": [{"medicine_id": med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def return_body(self, batch_id, quantity, unit=None, reason="supplier recall"):
        body = {"batch_id": batch_id, "quantity": quantity, "reason": reason}
        if unit:
            body["unit"] = unit
        return body

    def test_01_a_lot_left_as_loose_tablets_is_listed_for_return(self):
        sid = self.mk_supplier()
        med = self.mk_med("RL1")
        self.open_box(sid, med, "RL1-B1")
        b = self.batch_of(sid, med, "RL1-B1")
        self.assertEqual((b.quantity, b.loose_units), (0, PACK - 5))
        lot = next((x for x in self.lots(sid) if x["batch_id"] == b.id), None)
        self.assertIsNotNone(lot, "a batch holding only loose tablets was not offered for return")
        self.assertEqual(lot["quantity"], 0)
        self.assertEqual(lot["loose_units"], PACK - 5)
        self.assertEqual(lot["available_tablets"], PACK - 5)

    def test_02_returning_loose_tablets_prices_them_from_the_box(self):
        sid = self.mk_supplier()
        med = self.mk_med("RL2")
        self.open_box(sid, med, "RL2-B1")
        b = self.batch_of(sid, med, "RL2-B1")
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", self.return_body(b.id, PACK - 5, "tablet"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["amount"], round((PACK - 5) * BOX_PRICE / PACK, 2), places=2)
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == b.id).one()
            self.assertEqual((batch.quantity, batch.loose_units or 0), (0, 0))
            self.assertEqual(batch.status, "returned")
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == b.id).one()
            self.assertEqual((note.quantity, note.unit), (PACK - 5, "tablet"))
            move = (db.query(StockMovement)
                    .filter(StockMovement.batch_id == b.id, StockMovement.movement_type == "return_supplier").one())
            self.assertEqual(move.quantity_change, -(PACK - 5))  # the ledger counts tablets
        finally:
            db.close()

    def test_03_returning_more_tablets_than_the_lot_holds_is_refused(self):
        sid = self.mk_supplier()
        med = self.mk_med("RL3")
        self.open_box(sid, med, "RL3-B1")
        b = self.batch_of(sid, med, "RL3-B1")
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", self.return_body(b.id, PACK - 4, "tablet"))
        self.assertEqual(r.status_code, 400, r.text)

    def test_04_tablets_come_out_of_the_loose_stock_first_then_break_a_box(self):
        sid = self.mk_supplier()
        med = self.mk_med("RL4")
        self.open_box(sid, med, "RL4-B1", boxes=2)  # the lot is 1 whole box + 25 loose tablets
        b = self.batch_of(sid, med, "RL4-B1")
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == b.id).one()
            self.assertEqual((batch.quantity, batch.loose_units), (1, PACK - 5))
        finally:
            db.close()
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", self.return_body(b.id, PACK, "tablet"))
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == b.id).one()
            self.assertEqual((batch.quantity, batch.loose_units), (0, PACK - 5))  # 25 loose + 5 from a box
        finally:
            db.close()

    def test_05_whole_boxes_still_return_as_before(self):
        sid = self.mk_supplier()
        med = self.mk_med("RL5")
        po = self.mk_po_for(sid, med, 2, BOX_PRICE)
        self.assertEqual(self.receive(po, 2, batch="RL5-B1").status_code, 200)
        b = self.batch_of(sid, med, "RL5-B1")
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/returns", self.return_body(b.id, 2))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["amount"], 2 * BOX_PRICE, places=2)
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == b.id).one()
            self.assertEqual((note.quantity, note.unit), (2, "box"))
        finally:
            db.close()


if __name__ == "__main__":
    import unittest
    unittest.main()
