"""A return above the owner's limit waits as a request the owner can approve, instead of being refused.

A pharmacist with a large legitimate return had no way to escalate after #1249 made the owner's limit absolute.
`create_return_invoice` now records the return as a pending `ReturnApprovalRequest` and returns it to the till; the
owner approves (the return executes in the requester's name, the audit naming both) or rejects it, and nothing
pending moves stock, cash or the day's figures. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retreq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retreq.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog, Branch, Medicine, ReturnApprovalRequest, Sale, SaleItem, SaleReturn, SaleReturnItem, Shift, ShiftMember,
    StockMovement, User,
)
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("shift", "shift123")}


class ReturnApprovalRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            cls.branch_id = db.query(Branch).first().id
            cls.uid = {u.username: u.id for u in db.query(User).all()}
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "200"}}).status_code == 200
        opened = cls.c.post("/api/shifts/open", headers=cls.h["pharmacist"], json={"opening_cash": 2000})
        assert opened.status_code in (200, 400), opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ReturnApprovalRequest).delete()
            db.query(SaleReturnItem).delete()  # the items are an FK to the return; a bulk delete skips the cascade
            db.query(SaleReturn).delete()
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.commit()
        finally:
            db.close()
        # An invoice-less return is priced off the sale lines it consumes (#2089), so this test makes the sale it
        # returns, at the shelf price it read: the amount it then asks for is the one its own boxes came in at.
        sold = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": self.big_quantity(), "unit": "box"}],
        })
        self.assertEqual(200, sold.status_code, sold.text)

    def big_quantity(self):
        return max(2, int(200 / max(self.price, 1)) + 1)

    def _return(self, role, quantity, reason="customer changed their mind"):
        return self.c.post("/api/returns", headers=self.h[role], json={
            "branch_id": self.branch_id, "refund_method": "cash", "reason": reason,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box",
                       "batch_number": f"RETREQ-{role}-{quantity}",
                       # the lot is incidental setup for these tests (they test something else, not the batch
                       # rule): opening a lot by name is deliberate here, never the default (#2448)
                       "create_missing_batch": True,
                       "expiry_date": (date.today() + timedelta(days=365)).isoformat()}],
        })

    def test_a_big_return_becomes_a_pending_request_and_moves_nothing(self):
        r = self._return("pharmacist", self.big_quantity())
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), body)
        self.assertIsInstance(body.get("request_id"), int, body)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(SaleReturn).count(), 0, "nothing moves until the owner approves")
            req = db.get(ReturnApprovalRequest, body["request_id"])
            self.assertEqual(req.status, "pending")
            self.assertEqual(req.requested_by, self.uid["shift"])
            audit = (db.query(AuditLog).filter(AuditLog.action == "RETURN_APPROVAL_REQUESTED")
                     .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(audit, "the request is in the audit")
            self.assertEqual(audit.user_id, self.uid["shift"], "the audit names who asked")
        finally:
            db.close()

    def test_the_owner_approves_and_the_return_runs_in_the_requesters_name(self):
        body = self._return("pharmacist", self.big_quantity()).json()
        r = self.c.post(f"/api/return-approval-requests/{body['request_id']}/approve",
                        headers=self.h["admin"], json={"note": "checked the receipt"})
        self.assertEqual(r.status_code, 200, r.text)
        ret_id = r.json()["sale_return"]["id"]
        db = SessionLocal()
        try:
            ret = db.get(SaleReturn, ret_id)
            self.assertEqual(ret.user_id, self.uid["shift"], "the return is recorded in the pharmacist's name")
            req = db.get(ReturnApprovalRequest, body["request_id"])
            self.assertEqual(req.status, "approved")
            self.assertEqual(req.decided_by, self.uid["admin"])
            self.assertEqual(req.sale_return_id, ret_id)
            approved = (db.query(AuditLog).filter(AuditLog.action == "RETURN_APPROVED_BY_OWNER")
                        .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(approved, "the owner's approval is in the audit")
            self.assertEqual(approved.user_id, self.uid["admin"], "the audit names the owner")
            self.assertGreater(db.query(StockMovement).filter(StockMovement.reference_type == "RETURN",
                                                              StockMovement.reference_id == ret_id).count(), 0,
                               "the stock went back only on approval")
        finally:
            db.close()

    def test_only_the_owner_decides(self):
        body = self._return("pharmacist", self.big_quantity()).json()
        for action, payload in (("approve", {}), ("reject", {"note": "no"})):
            r = self.c.post(f"/api/return-approval-requests/{body['request_id']}/{action}",
                            headers=self.h["pharmacist"], json=payload)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json().get("code"), "return_request_decide_forbidden", r.json())
        db = SessionLocal()
        try:
            self.assertEqual(db.get(ReturnApprovalRequest, body["request_id"]).status, "pending")
            self.assertEqual(db.query(SaleReturn).count(), 0)
        finally:
            db.close()

    def test_the_owner_rejects_with_a_reason_and_nothing_moves(self):
        body = self._return("pharmacist", self.big_quantity()).json()
        no_note = self.c.post(f"/api/return-approval-requests/{body['request_id']}/reject",
                              headers=self.h["admin"], json={"note": " "})
        self.assertEqual(no_note.status_code, 400, no_note.text)
        self.assertEqual(no_note.json().get("code"), "return_request_note_required", no_note.json())
        r = self.c.post(f"/api/return-approval-requests/{body['request_id']}/reject",
                        headers=self.h["admin"], json={"note": "the box was opened"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            req = db.get(ReturnApprovalRequest, body["request_id"])
            self.assertEqual(req.status, "rejected")
            self.assertEqual(req.decision_note, "the box was opened")
            self.assertEqual(db.query(SaleReturn).count(), 0, "a refused return moves nothing")
        finally:
            db.close()

    def test_a_return_below_the_limit_still_runs_directly(self):
        r = self._return("pharmacist", 1)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("pending", r.json(), r.json())
        self.assertIn("id", r.json())

    def test_the_owner_lists_pending_requests_and_a_pharmacist_sees_their_own(self):
        body = self._return("pharmacist", self.big_quantity()).json()
        owner = self.c.get("/api/return-approval-requests?status=pending", headers=self.h["admin"])
        self.assertEqual(owner.status_code, 200, owner.text)
        self.assertIn(body["request_id"], [r["id"] for r in owner.json()])
        mine = self.c.get("/api/return-approval-requests", headers=self.h["pharmacist"])
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertTrue(all(r["requested_by"]["id"] == self.uid["shift"] for r in mine.json()), mine.json())


if __name__ == "__main__":
    unittest.main()
