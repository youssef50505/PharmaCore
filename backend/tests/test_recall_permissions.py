"""Lot Recalls: role matrix, branch scoping of the detail view, audit trail and input validation.
Isolated temporary SQLite database (same harness as test_batch_recall)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_batch_recall as _recall  # noqa: E402
from test_purchases_hunt import SessionLocal  # noqa: E402
from app.models import AuditLog, User  # noqa: E402

_Base = _recall.BatchRecallTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class RecallPermissionTests(_Base):
    locals().update(_INHERITED)

    def test_role_matrix_on_every_endpoint(self):
        med, ids, br, sup = self.lot("RP1")
        rid = self.open_recall(med).json()["id"]
        for role in ("assistant", "cashier"):
            self.assertEqual(self.call(role, "GET", "/api/recalls").status_code, 403, role)
            self.assertEqual(self.call(role, "GET", f"/api/recalls/{rid}").status_code, 403, role)
            self.assertEqual(self.call(role, "POST", f"/api/recalls/{rid}/close", {"action": "release"}).status_code, 403, role)
            self.assertEqual(self.open_recall(med, "LOT-Z", role).status_code, 403, role)
        self.assertEqual([self.status(i)[0] for i in ids], ["recalled", "recalled"])  # a refused call changed nothing
        for path in ("/api/recalls", f"/api/recalls/{rid}"):
            self.assertEqual(self.call("pharmacist", "GET", path).status_code, 200, path)

    def test_detail_for_a_branch_limited_user_shows_only_their_branch(self):
        med, ids, br, sup = self.lot("RP2")
        rid = self.open_recall(med).json()["id"]
        db = SessionLocal()
        try:
            own = db.query(User).filter(User.username == "pharmacist").first().branch_id
        finally:
            db.close()
        d = self.call("pharmacist", "GET", f"/api/recalls/{rid}").json()
        self.assertTrue(all(b["branch_id"] == own for b in d["batches"]), d["batches"])
        full = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        self.assertEqual({b["branch_id"] for b in full["batches"]}, set(br))

    def test_open_and_close_write_audit_rows_with_the_user(self):
        med, ids, br, sup = self.lot("RP3")
        rid = self.open_recall(med).json()["id"]
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"})
        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.entity_type == "recall", AuditLog.entity_id == str(rid)).order_by(AuditLog.id).all()
            self.assertEqual([r.action for r in rows], ["BATCH_RECALL_OPENED", "BATCH_RECALL_CLOSED"])
            self.assertTrue(all(r.username == "admin" for r in rows))
        finally:
            db.close()

    def test_validation(self):
        med, ids, br, sup = self.lot("RP4")
        rid = self.open_recall(med).json()["id"]
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "destroy"}).status_code, 422)
        self.assertEqual(self.call("admin", "GET", "/api/recalls?status=bogus").status_code, 422)
        self.assertEqual(self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "   "}).json()["code"], "batch_number_required")
        self.assertEqual(self.call("admin", "POST", "/api/recalls", {"medicine_id": 99999999, "batch_number": "L"}).json()["code"], "medicine_not_found")

    def test_release_leaves_a_batch_already_returned_to_the_supplier(self):
        med, ids, br, sup = self.lot("RP5")
        rid = self.open_recall(med).json()["id"]
        self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        c = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"}).json()
        self.assertEqual(c["units_released"], 4)
        self.assertEqual((self.status(ids[0]), self.status(ids[1])), (("returned", 0), ("active", 4)))

    def test_page_deny_blocks_reads_and_writes(self):
        """A page:recalls deny must hold on the API, not only hide the page (was require_roles only)."""
        med, ids, br, sup = self.lot("RP6")
        rid = self.open_recall(med).json()["id"]
        db = SessionLocal()
        try:
            db.query(User).filter(User.username == "inventory").first().perm_deny = '["page:recalls"]'
            db.commit()
        finally:
            db.close()
        try:
            login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
            h = {"Authorization": f"Bearer {login.json()['access_token']}"}
            self.assertEqual(self.c.get("/api/recalls", headers=h).json()["code"], "page_forbidden")
            self.assertEqual(self.c.get(f"/api/recalls/{rid}", headers=h).json()["code"], "page_forbidden")
            self.assertEqual(self.c.post("/api/recalls", json={"medicine_id": med, "batch_number": "L"}, headers=h).json()["code"], "page_forbidden")
            self.assertEqual(self.c.post(f"/api/recalls/{rid}/close", json={"action": "keep"}, headers=h).json()["code"], "page_forbidden")
            self.assertEqual(self.call("admin", "GET", f"/api/recalls/{rid}").json()["status"], "open")  # nothing changed
        finally:
            db = SessionLocal()
            try:
                db.query(User).filter(User.username == "inventory").first().perm_deny = None
                db.commit()
            finally:
                db.close()
