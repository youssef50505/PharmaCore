"""Customer return after the recalled lot already went back to the supplier: the batch it was sold from is closed
('returned'), and pouring the units into it would hide live stock in a dead row - not sellable, not returnable
again, invisible to counts and to the recall page. The units must land in a sibling row of the same lot, back in
quarantine while the recall is open, with the refund movement naming the batch that really received them.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, Supplier, clock  # noqa: E402
from app.models import BatchRecallItem, Branch, Shift, ShiftMember, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class RecallClosedBatchReturnTests(_Base):
    locals().update(_INHERITED)

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def batches(self, med):
        db = SessionLocal()
        try:
            return sorted((b.id, b.branch_id, b.status, b.quantity) for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med))
        finally:
            db.close()

    def _sold_lot_recalled_and_taken_back(self, tag, close_action):
        """Lot sold from, recalled, the recall closed with close_action, then the recalled units sent back to the
        supplier so the original batch is closed. Returns what a customer return of the sold units needs."""
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:2]
            sup = Supplier(name_en="SKE" + tag, name_ar="مورد", is_active=True)
            m = Medicine(name_en="KE" + tag, name_ar="دواء", barcode="KE" + tag, category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            b0 = MedicineBatch(medicine_id=m.id, branch_id=br[0], supplier_id=sup.id, batch_number="KE-LOT-" + tag,
                               expiry_date=clock.today() + timedelta(days=200), quantity=6, initial_quantity=6,
                               purchase_price=3, selling_price=6, status="active")
            db.add(b0)
            db.commit()
            med, lot_batch, branch, supplier = m.id, b0.id, br[0], sup.id
        finally:
            db.close()

        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": branch, "items": [{"medicine_id": med, "quantity": 2}], "payment_method": "cash", "amount_paid": 100})
        self.assertEqual(sale.status_code, 200, sale.text)
        rec = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "KE-LOT-" + tag, "reason": "supplier notice"})
        self.assertEqual(rec.status_code, 200, rec.text)
        recall_id = rec.json()["id"]
        cl = self.call("admin", "POST", f"/api/recalls/{recall_id}/close", {"action": close_action})
        self.assertEqual(cl.status_code, 200, cl.text)
        ret = self.call("admin", "POST", f"/api/suppliers/{supplier}/returns", {"batch_id": lot_batch, "quantity": 4, "reason": "recall"})
        self.assertEqual(ret.status_code, 200, ret.text)
        return med, lot_batch, sale.json()["id"], sale.json()["items"][0]["id"], recall_id

    def _returned_sibling(self, med, lot_batch, sale_id, sale_item_id):
        back = self.call("admin", "POST", f"/api/sales/{sale_id}/returns", {"items": [{"sale_item_id": sale_item_id, "quantity": 2}]})
        self.assertEqual(back.status_code, 200, back.text)
        rows = self.batches(med)
        self.assertEqual(len(rows), 2, rows)
        self.assertIn((lot_batch, rows[0][1], "returned", 0), rows)
        return next(r for r in rows if r[0] != lot_batch)

    def test_return_after_keep_close_rejoins_the_keeping_recalls_quarantine(self):
        med, lot_batch, sale_id, sale_item_id, recall_id = self._sold_lot_recalled_and_taken_back("K1", "keep")
        sibling = self._returned_sibling(med, lot_batch, sale_id, sale_item_id)
        self.assertEqual(sibling[2:], ("recalled", 2))  # the keep-close still holds the lot in quarantine
        db = SessionLocal()
        try:
            item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall_id, BatchRecallItem.batch_id == sibling[0]).first()
            self.assertIsNotNone(item)  # the keeping recall documents where the returned units went
            self.assertEqual(item.quantity, 2)
        finally:
            db.close()

    def test_return_after_release_close_lands_back_on_sale(self):
        med, lot_batch, sale_id, sale_item_id, recall_id = self._sold_lot_recalled_and_taken_back("R1", "release")
        sibling = self._returned_sibling(med, lot_batch, sale_id, sale_item_id)
        self.assertEqual(sibling[2:], ("active", 2))  # a release-close frees the lot again
        db = SessionLocal()
        try:
            item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall_id, BatchRecallItem.batch_id == sibling[0]).first()
            self.assertIsNone(item)
        finally:
            db.close()

    def test_return_after_supplier_takeback_requarantines_in_a_sibling_batch(self):
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:2]
            sup = Supplier(name_en="SCB", name_ar="مورد", is_active=True)
            m = Medicine(name_en="CB1", name_ar="دواء", barcode="CB1", category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            b0 = MedicineBatch(medicine_id=m.id, branch_id=br[0], supplier_id=sup.id, batch_number="CB1-LOT",
                               expiry_date=clock.today() + timedelta(days=200), quantity=6, initial_quantity=6,
                               purchase_price=3, selling_price=6, status="active")
            db.add(b0)
            db.commit()
            med, lot_batch, branch = m.id, b0.id, br[0]
            supplier = sup.id
        finally:
            db.close()

        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": branch, "items": [{"medicine_id": med, "quantity": 2}], "payment_method": "cash", "amount_paid": 100})
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id = sale.json()["id"]
        sale_item_id = sale.json()["items"][0]["id"]

        rec = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "CB1-LOT", "reason": "supplier notice"})
        self.assertEqual(rec.status_code, 200, rec.text)
        recall_id = rec.json()["id"]
        ret = self.call("admin", "POST", f"/api/suppliers/{supplier}/returns", {"batch_id": lot_batch, "quantity": 4, "reason": "recall"})
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertEqual(self.batches(med), [(lot_batch, branch, "returned", 0)])

        back = self.call("admin", "POST", f"/api/sales/{sale_id}/returns", {"items": [{"sale_item_id": sale_item_id, "quantity": 2}]})
        self.assertEqual(back.status_code, 200, back.text)

        rows = self.batches(med)
        self.assertEqual(len(rows), 2, rows)  # the closed batch was not revived; a sibling holds the units
        sibling = next(r for r in rows if r[0] != lot_batch)
        self.assertEqual(sibling[2:], ("recalled", 2))  # back in quarantine, not on sale
        self.assertIn((lot_batch, branch, "returned", 0), rows)

        db = SessionLocal()
        try:
            mv = db.query(StockMovement).filter(StockMovement.movement_type == "refund", StockMovement.medicine_id == med).one()
            self.assertEqual(mv.batch_id, sibling[0])  # the movement names the batch that really received the units
            item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall_id, BatchRecallItem.batch_id == sibling[0]).one()
            self.assertEqual(item.quantity, 2)  # the head's units_quarantined counts what the batch really holds
        finally:
            db.close()

        head = self.call("admin", "GET", f"/api/recalls/{recall_id}").json()
        self.assertEqual(head["units_quarantined"], 6)  # 4 taken back by the supplier + 2 returned by the customer

        close = self.call("admin", "POST", f"/api/recalls/{recall_id}/close", {"action": "release"})
        self.assertEqual((close.status_code, close.json()["units_released"]), (200, 2), close.text)
        self.assertEqual(self.batches(med), [(lot_batch, branch, "returned", 0), (sibling[0], branch, "active", 2)])

    def test_sale_never_offers_an_expired_sibling_created_by_a_return(self):
        """A return into a disposed lot that is also past its expiry lands in an expired sibling; FEFO must never sell it."""
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:1]
            sup = Supplier(name_en="SCX", name_ar="مورد", is_active=True)
            m = Medicine(name_en="CB2", name_ar="دواء", barcode="CB2", category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            b0 = MedicineBatch(medicine_id=m.id, branch_id=br[0], supplier_id=sup.id, batch_number="CB2-LOT",
                               expiry_date=clock.today() + timedelta(days=30), quantity=4, initial_quantity=4,
                               purchase_price=3, selling_price=6, status="active")
            db.add(b0)
            db.commit()
            med, lot_batch, branch = m.id, b0.id, br[0]
        finally:
            db.close()

        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": branch, "items": [{"medicine_id": med, "quantity": 2}], "payment_method": "cash", "amount_paid": 100})
        sale_id, sale_item_id = sale.json()["id"], sale.json()["items"][0]["id"]

        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).get(lot_batch)
            b.status, b.expiry_date = "disposed", clock.today() - timedelta(days=1)  # disposed while expired
            db.commit()
        finally:
            db.close()

        back = self.call("admin", "POST", f"/api/sales/{sale_id}/returns", {"items": [{"sale_item_id": sale_item_id, "quantity": 2}]})
        self.assertEqual(back.status_code, 200, back.text)
        rows = self.batches(med)
        sibling = next(r for r in rows if r[0] != lot_batch)
        # #1701: the sibling carries the lot's past expiry, so it is explicit expired stock now - before, it was written
        # `active` with a past date and only FEFO's date filter kept it off the till, which is the lie #1701 fixed
        self.assertEqual(sibling[2:], ("expired", 2))

        sale2 = self.call("admin", "POST", "/api/sales", {"branch_id": branch, "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 50})
        self.assertEqual(sale2.status_code, 400, sale2.text)  # FEFO sees no non-expired active stock
        self.assertEqual(self.batches(med), rows)  # the expired sibling was not touched
