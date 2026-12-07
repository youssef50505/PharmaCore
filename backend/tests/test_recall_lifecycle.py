"""The recall lifecycle, end to end: a recalled lot cannot be sold, a released lot sells again, a kept lot stays
unsellable, and a disposed lot is off the shelf.

Coverage, not a fix: every assertion below already holds on `main`. The point is that it keeps holding - the four
steps (recall, release, keep, dispose) are each pinned somewhere, but nothing walks the whole path, and nothing
checks that a released lot is sellable again through the till. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, Supplier, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_INHERITED = {n: None for n in dir(_hunt.PurchaseHuntTests) if n.startswith("test_")}


class RecallLifecycleTests(_hunt.PurchaseHuntTests):
    locals().update(_INHERITED)

    def lot(self, tag, qty=4):
        db = SessionLocal()
        try:
            branch = db.query(Branch).order_by(Branch.id).first().id
            sup = Supplier(name_en="S" + tag, name_ar="مورد", is_active=True)
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=branch, supplier_id=sup.id, batch_number="LOT-" + tag,
                              expiry_date=clock.today() + timedelta(days=200), quantity=qty, initial_quantity=qty,
                              purchase_price=3, selling_price=6, status="active")
            db.add(b)
            db.commit()
            return m.id, b.id, branch
        finally:
            db.close()

    def batch(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return (b.status, b.quantity)
        finally:
            db.close()

    def sell(self, med, branch, qty=1):
        return self.call("admin", "POST", "/api/sales",
                         {"branch_id": branch, "items": [{"medicine_id": med, "quantity": qty}],
                          "payment_method": "cash", "amount_paid": 100000})

    def recall(self, med, tag):
        r = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "LOT-" + tag, "reason": "supplier notice"})
        assert r.status_code == 200, r.text
        return r.json()

    def test_a_released_lot_sells_again_and_a_kept_lot_does_not(self):
        med, batch_id, branch = self.lot("RLC1")
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})

        recall = self.recall(med, "RLC1")
        self.assertEqual((recall["status"], recall["units_quarantined"]), ("open", 4), recall)
        self.assertEqual(self.batch(batch_id), ("recalled", 4))
        self.assertEqual(self.sell(med, branch).json().get("code"), "stock_insufficient")

        released = self.call("admin", "POST", f"/api/recalls/{recall['id']}/close", {"action": "release"})
        self.assertEqual((released.status_code, released.json()["units_released"]), (200, 4), released.text)
        self.assertEqual(self.batch(batch_id), ("active", 4))

        # the point of this file: a released lot is sellable again through the till, not only in the audit row
        sold = self.sell(med, branch)
        self.assertEqual(sold.status_code, 200, sold.text)
        self.assertIsNotNone(sold.json().get("invoice_number"))
        self.assertEqual(self.batch(batch_id), ("active", 3))

        # a second recall on the same lot, this time kept
        again = self.recall(med, "RLC1")
        self.assertEqual(again["units_quarantined"], 3, again)
        kept = self.call("admin", "POST", f"/api/recalls/{again['id']}/close", {"action": "keep"})
        self.assertEqual((kept.status_code, kept.json()["status"], kept.json()["close_action"]), (200, "closed", "keep"), kept.text)
        self.assertEqual(self.batch(batch_id), ("recalled", 3))
        self.assertEqual(self.sell(med, branch).json().get("code"), "stock_insufficient")

    def test_a_disposed_recalled_lot_is_off_the_shelf(self):
        med, batch_id, branch = self.lot("RLC2")
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})
        recall = self.recall(med, "RLC2")
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{recall['id']}/close", {"action": "keep"}).status_code, 200)

        disp = self.call("admin", "POST", f"/api/expirations/{batch_id}/action?action=dispose&reason=recalled%20lot%20destroyed")
        self.assertEqual(disp.status_code, 200, disp.text)
        self.assertEqual(disp.json()["cleared_boxes"], 4, disp.text)
        self.assertEqual(self.batch(batch_id), ("disposed", 0))
        self.assertEqual(self.sell(med, branch).json().get("code"), "stock_insufficient")
