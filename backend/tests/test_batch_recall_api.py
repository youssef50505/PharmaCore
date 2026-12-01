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
