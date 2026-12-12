"""Lot Recalls API contract: validation, role gates, list filters/pagination, detail scoping, audit trail, and
close semantics for batches that left quarantine. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_batch_recall import BatchRecallTests as _B, SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import AuditLog, BatchRecall  # noqa: E402

_INH = {n: None for n in dir(_B) if n.startswith("test_")}


class BatchRecallApiTests(_B):
    locals().update(_INH)

    def audit(self, action, entity_id):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == action, AuditLog.entity_id == str(entity_id)).count()
        finally:
            db.close()

    def test_open_leaves_returned_and_expired_batches_alone(self):
        med, ids, br, sup = self.lot("RV3")
        db = SessionLocal()
        try:
            db.get(MedicineBatch, ids[1]).status = "returned"
            db.commit()
        finally:
            db.close()
        r = self.open_recall(med).json()
        self.assertEqual(r["units_quarantined"], 6)
        self.assertEqual([self.status(i)[0] for i in ids], ["recalled", "returned"])
        rid = r["id"]
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"})
        self.assertEqual([self.status(i)[0] for i in ids], ["active", "returned"])  # release never revives a returned batch

    def test_lookup_by_barcode_and_lot(self):
        med, ids, br, sup = self.lot("RL1")
        # no recall yet: a clean answer, not an error
        r = self.call("admin", "GET", "/api/recalls/lookup?barcode=RL1&batch_number=lot-a")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual((d["medicine_id"], d["recall"]), (med, None))
        self.assertEqual(len(d["batches"]), 2)
        self.assertEqual({b["batch_id"] for b in d["batches"]}, set(ids))
        # open a recall: the same lookup now answers it, with quarantined batches
        rid = self.open_recall(med, lot="LOT-A").json()["id"]
        d = self.call("admin", "GET", "/api/recalls/lookup?barcode=RL1&batch_number=LOT-A").json()
        self.assertEqual((d["recall"]["id"], d["recall"]["status"], d["recall"]["units_quarantined"]), (rid, "open", 10))
        self.assertEqual({b["status"] for b in d["batches"]}, {"recalled"})
        # closing it with keep: the lookup reports the closed recall and its action
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"})
        d = self.call("admin", "GET", "/api/recalls/lookup?barcode=RL1&batch_number=LOT-A").json()
        self.assertEqual((d["recall"]["status"], d["recall"]["close_action"]), ("closed", "keep"))

    def test_lookup_matches_a_carton_gtin14_of_the_stored_ean13(self):
        med, ids, br, sup = self.lot("6221001999022")
        self.open_recall(med)
        r = self.call("admin", "GET", "/api/recalls/lookup?barcode=06221001999022&batch_number=LOT-A")
        self.assertEqual((r.status_code, (r.json().get("recall") or {}).get("status")), (200, "open"), r.text)

    def test_units_held_now_follows_the_stock_still_in_quarantine(self):
        """After a recall opens, a count or a disposal changes what is really held: the recall list must not keep
        showing the number from the day it opened (it said 76 units when none were left)."""
        med, ids, br, sup = self.lot("RC-LIVE")
        rid = self.open_recall(med).json()["id"]
        r = self.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": ids[0], "physical_quantity": 9}])
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.call("admin", "GET", "/api/recalls").json()
        row = {x["id"]: x for x in (rows["rows"] if isinstance(rows, dict) else rows)}[rid]
        self.assertEqual((row["units_held_now"], row["units_quarantined"]), (13, 10))  # 9 + 4 held now; 10 at recall time
        self.assertEqual(self.call("admin", "POST", f"/api/expirations/{ids[1]}/action?action=dispose").status_code, 200)
        self.assertEqual(self.call("admin", "GET", f"/api/recalls/{rid}").json()["units_held_now"], 9)
        closed = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"}).json()
        # `keep` is the close that leaves the batches recalled: the units are still held, so the live number stays.
        # This line used to assert None here - it pinned the defect the pack-check then reported as "closed" (#1798,
        # #1820). `release` is the close that frees them, and that one has no live number to give.
        self.assertEqual((closed["units_held_now"], closed["units_quarantined"]), (9, 10))

    def test_lookup_unknown_barcode_is_404_and_params_are_validated(self):
        r = self.call("admin", "GET", "/api/recalls/lookup?barcode=NOPE123&batch_number=X")
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_barcode_not_found"))
        r = self.call("admin", "GET", "/api/recalls/lookup?barcode=RL1")
        self.assertEqual(r.status_code, 422)  # batch_number is required
        r = self.c.get("/api/recalls/lookup?barcode=RL1&batch_number=X")
        self.assertEqual(r.status_code, 401)  # unauthenticated

    def test_lookup_matches_arabic_indic_barcode_digits_and_scopes_branches(self):
        med, ids, br, sup = self.lot("123")  # ASCII barcode 123
        self.open_recall(med)
        r = self.call("admin", "GET", "/api/recalls/lookup?barcode=١٢٣&batch_number=LOT-A")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["medicine_id"], med)
        # the Maadi pharmacist only sees their own branch's batches
        d = self.c.get("/api/recalls/lookup?barcode=123&batch_number=LOT-A", headers=self.inv_headers()).json()
        self.assertEqual(len(d["batches"]), 1)
        self.assertEqual(d["batches"][0]["branch_id"], br[1])

    def test_detail_reports_quantity_now_after_a_sale_return_and_closed_head_fields(self):
        med, ids, br, sup = self.lot("RV9")
        rid = self.open_recall(med).json()["id"]
        db = SessionLocal()
        try:
            db.get(MedicineBatch, ids[0]).quantity = 2  # units left the quarantined batch (return/dispose path)
            db.commit()
        finally:
            db.close()
        d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        self.assertEqual([(b["quantity_at_recall"], b["quantity_now"]) for b in d["batches"]], [(6, 2), (4, 4)])
        self.assertEqual(d["units_quarantined"], 10)  # the head keeps the quantity at recall time
        self.assertTrue(d["created_at"] and d["closed_at"] is None and d["close_action"] == "")
        c = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"}).json()
        self.assertTrue(c["closed_at"])

    def test_audit_trail_for_open_and_close(self):
        med, ids, br, sup = self.lot("RV11")
        rid = self.open_recall(med).json()["id"]
        self.assertEqual(self.audit("BATCH_RECALL_OPENED", rid), 1)
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"})
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"})  # refused, must not log twice
        self.assertEqual(self.audit("BATCH_RECALL_CLOSED", rid), 1)
