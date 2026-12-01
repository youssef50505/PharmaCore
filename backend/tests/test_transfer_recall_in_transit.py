"""A lot recalled while a transfer is on the road lands quarantined at the destination (or back at the source on cancel),
never as sellable stock, and closing the recall with 'release' frees it. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_transfer_in_transit import TransferInTransitTests as _T, SessionLocal, MedicineBatch  # noqa: E402
from app.models import BatchRecallItem  # noqa: E402

_INH = {n: None for n in dir(_T) if n.startswith("test_")}


class TransferRecallInTransitTests(_T):
    locals().update(_INH)

    def rows(self, med):
        db = SessionLocal()
        try:
            return sorted((b.branch_id, b.status, b.quantity) for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med))
        finally:
            db.close()

    def recall(self, med, num):
        r = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": num, "reason": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_receive_after_recall_is_quarantined_and_releasable(self):
        med, src, dst = self.stock("RT1", [5])
        tid = self.ship(med, src, dst, 5).json()["id"]
        rid = self.recall(med, "RT1-0")
        self.assertEqual(self.call("admin", "POST", f"/api/transfers/{tid}/receive").status_code, 200)
        self.assertEqual(self.rows(med), [(src, "recalled", 0), (dst, "recalled", 5)])
        db = SessionLocal()
        try:
            self.assertEqual(sum(i.quantity for i in db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == rid, BatchRecallItem.branch_id == dst)), 5)
        finally:
            db.close()
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"}).status_code, 200)
        self.assertEqual(self.rows(med), [(src, "active", 0), (dst, "active", 5)])

    def test_cancel_after_recall_goes_back_quarantined(self):
        med, src, dst = self.stock("RT2", [5])
        tid = self.ship(med, src, dst, 5).json()["id"]
        self.recall(med, "RT2-0")
        self.assertEqual(self.call("admin", "POST", f"/api/transfers/{tid}/cancel").status_code, 200)
        self.assertEqual(self.rows(med), [(src, "recalled", 5)])  # the units rejoin the quarantined batch, none sellable

    def test_no_recall_still_lands_active(self):
        med, src, dst = self.stock("RT3", [5])
        tid = self.ship(med, src, dst, 5).json()["id"]
        self.call("admin", "POST", f"/api/transfers/{tid}/receive")
        self.assertEqual(self.rows(med), [(src, "active", 0), (dst, "active", 5)])

    def test_branch_with_shipment_on_the_road_cannot_be_deleted(self):
        from urllib.parse import quote
        from app.models import Branch, User
        med, src, dst = self.stock("RT4", [5])
        tid = self.ship(med, src, dst, 5).json()["id"]
        db = SessionLocal()
        try:
            db.query(User).filter(User.branch_id == dst).update({"branch_id": src})
            name = db.query(Branch).filter(Branch.id == dst).first().name_en
            db.commit()
        finally:
            db.close()
        r = self.call("admin", "DELETE", f"/api/branches/{dst}?confirm={quote(name)}")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "branch_has_in_transit"), r.text)
        self.assertEqual(self.call("admin", "POST", f"/api/transfers/{tid}/receive").status_code, 200)  # shipment intact
