"""Transfers that travel: shipping takes stock off the source shelf at once, the destination confirms receipt (stock lands
there), or the sender cancels (stock goes back). Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class TransferInTransitTests(_Base):
    locals().update(_INHERITED)

    def stock(self, tag, qtys):
        """A medicine with one batch per quantity at the source branch (earlier expiry first). Returns ids."""
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()]
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=1)
            db.add(m)
            db.flush()
            for i, q in enumerate(qtys):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=br[0], batch_number=f"{tag}-{i}", expiry_date=clock.today() + timedelta(days=100 + 50 * i),
                                     quantity=q, initial_quantity=q, purchase_price=3, selling_price=6, status="active"))
            db.commit()
            return m.id, br[0], br[1]
        finally:
            db.close()

    def qty(self, med, branch):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == branch))
        finally:
            db.close()

    def ship(self, med, src, dst, q, role="admin"):
        return self.call(role, "POST", "/api/transfers/ship", {"from_branch_id": src, "to_branch_id": dst, "medicine_id": med, "quantity": q})

    def test_ship_then_receive_moves_stock_across_batches(self):
        med, src, dst = self.stock("TR1", [4, 10])
        r = self.ship(med, src, dst, 7)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "in_transit"), r.text)
        tid = r.json()["id"]
        self.assertEqual((self.qty(med, src), self.qty(med, dst)), (7, 0))  # left the shelf, not arrived
        listed = self.call("admin", "GET", "/api/transfers/in-transit").json()
        row = next(t for t in listed if t["id"] == tid)
        self.assertEqual((row["quantity"], [b["quantity"] for b in row["batches"]]), (7, [4, 3]))
        done = self.call("admin", "POST", f"/api/transfers/{tid}/receive")
        self.assertEqual((done.status_code, done.json()["status"]), (200, "completed"), done.text)
        self.assertEqual((self.qty(med, src), self.qty(med, dst)), (7, 7))
        self.assertFalse(any(t["id"] == tid for t in self.call("admin", "GET", "/api/transfers/in-transit").json()))
        again = self.call("admin", "POST", f"/api/transfers/{tid}/receive")
        self.assertEqual((again.status_code, again.json()["code"]), (400, "transfer_not_in_transit"))
        self.assertEqual(self.call("admin", "POST", f"/api/transfers/{tid}/cancel").json()["code"], "transfer_not_in_transit")
        db = SessionLocal()
        try:
            kinds = sorted((m.movement_type, m.quantity_change) for m in db.query(StockMovement).filter(StockMovement.medicine_id == med))
        finally:
            db.close()
        self.assertEqual(sum(q for k, q in kinds if k == "transfer_in"), 7)
        self.assertEqual(sum(q for k, q in kinds if k == "transfer_out"), -7)

    def test_cancel_returns_stock_to_the_source(self):
        med, src, dst = self.stock("TR2", [5])
        tid = self.ship(med, src, dst, 5).json()["id"]
        self.assertEqual(self.qty(med, src), 0)
        c = self.call("admin", "POST", f"/api/transfers/{tid}/cancel")
        self.assertEqual((c.status_code, c.json()["status"]), (200, "cancelled"), c.text)
        self.assertEqual((self.qty(med, src), self.qty(med, dst)), (5, 0))
        self.assertEqual(self.call("admin", "POST", f"/api/transfers/{tid}/receive").json()["code"], "transfer_not_in_transit")

    def test_branch_with_a_transfer_on_the_road_cannot_be_deactivated(self):
        """D48: deleting such a branch is refused (branch_has_in_transit) but deactivating it was not, so the receipt landed in a hidden branch."""
        med, src, _dst = self.stock("TR-D48", [5])
        r = self.call("admin", "POST", "/api/branches", {"name_en": "Road Branch", "name_ar": "فرع الطريق", "code": "RD48"})
        self.assertEqual(r.status_code, 200, r.text)
        bid = r.json()["id"]
        shipped = self.ship(med, src, bid, 2)
        self.assertEqual(shipped.status_code, 200, shipped.text)
        off = self.call("admin", "PATCH", f"/api/branches/{bid}", {"is_active": False})
        self.assertEqual(off.status_code, 400, off.text)
        self.assertEqual(off.json().get("code") or off.json().get("error", {}).get("code"), "branch_has_in_transit", off.text)
        back = self.call("admin", "POST", f"/api/transfers/{shipped.json()['id']}/cancel")
        self.assertEqual(back.status_code, 200, back.text)
        ok = self.call("admin", "PATCH", f"/api/branches/{bid}", {"is_active": False})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_refusals(self):
        med, src, dst = self.stock("TR3", [3])
        self.assertEqual(self.ship(med, src, src, 1).json()["code"], "transfer_same_branch")
        self.assertEqual(self.ship(med, src, dst, 99).json()["code"], "stock_insufficient")
        self.assertEqual(self.qty(med, src), 3)  # a refused shipment changes nothing
        self.assertEqual(self.call("cashier", "POST", "/api/transfers/ship", {"from_branch_id": src, "to_branch_id": dst, "medicine_id": med, "quantity": 1}).status_code, 403)
        self.assertEqual(self.call("admin", "POST", "/api/transfers/999999/receive").status_code, 404)
