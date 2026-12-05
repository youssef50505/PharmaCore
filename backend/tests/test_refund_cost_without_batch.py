"""A refund whose sale line no longer names a batch is priced from the medicine, not from nothing.

_refund_box_cost reads the box cost off the batch the stock goes back into. When the line has no usable batch (a seeded
or legacy row) it has to fall back to the medicine's own purchase price; the fallback called a helper that only exists
inside another function, so the refund raised NameError and the till returned a 500 instead of the money.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, clock  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

BOX_PRICE = 24.0


class RefundCostWithoutBatchTests(_Base):
    locals().update(_INHERITED)

    def mk_med(self, tag):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=BOX_PRICE, selling_price=48, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-B1",
                                 expiry_date=clock.today() + timedelta(days=200), quantity=5, initial_quantity=5,
                                 purchase_price=BOX_PRICE, selling_price=48, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def sell(self, med_id, qty=1):
        self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 500})
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": self.branch_id, "payment_method": "cash",
                                                       "amount_paid": 200,
                                                       "items": [{"medicine_id": med_id, "quantity": qty, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_a_refund_with_no_batch_on_the_line_is_priced_from_the_medicine(self):
        med = self.mk_med("RC1")
        sale_id = self.sell(med)
        db = SessionLocal()
        try:
            item = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            item.batch_id = None  # a seeded or legacy line: nothing to read the cost off
            db.commit()
            item_id = item.id
        finally:
            db.close()
        r = self.call("admin", "POST", f"/api/sales/{sale_id}/returns",
                      {"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "customer changed mind"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            move = (db.query(StockMovement)
                    .filter(StockMovement.movement_type == "refund", StockMovement.medicine_id == med).one())
            self.assertAlmostEqual(float(move.unit_cost), BOX_PRICE, places=2)
            self.assertAlmostEqual(float(move.unit_cost_per_tablet), BOX_PRICE / 30, places=3)
        finally:
            db.close()


if __name__ == "__main__":
    import unittest
    unittest.main()
