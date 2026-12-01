"""Barcode & QR Studio security matrix (page "barcodes").

The Studio's scanner lookup (GET /api/medicines/barcode/{barcode}) must honor the
owner's per-employee page deny: hiding the menu entry without the API behind it
leaves the deny unenforced (same class as the suppliers gate fix #529 and the
expirations export #461). Also pins the role gate, the branch guard on the
lookup's branch_id parameter, and the ACCESS_DENIED audit row."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barsec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'barsec.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),      # branch 1
    "assistant": ("assistant", "assist123"),        # branch 1
    "delivery": ("delivery", "deliver123"),         # branch 1
    "pharmacist_b2": ("inventory", "inv123"),       # pharmacist role, branch 2 (Maadi)
}

BARCODE = "6221001000106"  # Brufen 400mg from the demo seed


class BarcodeStudioSecurity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for k, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (k, r.text)
            cls.h[k] = {"Authorization": "Bearer " + r.json()["access_token"]}
        users = cls.c.get("/api/users", headers=cls.h["admin"]).json()
        cls.uid = {u["username"]: u["id"] for u in users}

    def _set_perms(self, username, allow=(), deny=()):
        r = self.c.put(
            f"/api/users/{self.uid[username]}/permissions",
            headers=self.h["admin"], json={"allow": list(allow), "deny": list(deny)},
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_lookup_role_matrix(self):
        # every role that owns the barcodes page reads the lookup; delivery never does
        for role in ("admin", "pharmacist", "assistant", "pharmacist_b2"):
            r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h[role])
            self.assertEqual(r.status_code, 200, (role, r.text))
            self.assertEqual(r.json()["barcode"], BARCODE, role)
        r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h["delivery"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "role_forbidden")

    def test_page_deny_blocks_lookup(self):
        # owner takes the barcodes page away from one assistant: the API behind it must close too
        self._set_perms("assistant", deny=["page:barcodes"])
        try:
            r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h["assistant"])
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json()["code"], "page_forbidden")
        finally:
            self._set_perms("assistant")

    def test_page_deny_writes_access_denied_audit(self):
        self._set_perms("assistant", deny=["page:barcodes"])
        try:
            r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h["assistant"])
            self.assertEqual(r.status_code, 403, r.text)
        finally:
            self._set_perms("assistant")
        db = SessionLocal()
        try:
            row = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == "ACCESS_DENIED",
                    AuditLog.username == "assistant",
                    AuditLog.entity_id == f"/api/medicines/barcode/{BARCODE}",
                )
                .order_by(AuditLog.id.desc())
                .first()
            )
            self.assertIsNotNone(row, "denied lookup must leave an ACCESS_DENIED audit row")
            self.assertIn("barcodes", row.details)
        finally:
            db.close()

    def test_page_allow_does_not_override_role_gate(self):
        # the role check runs first: granting the page to delivery must not open the lookup
        self._set_perms("delivery", allow=["page:barcodes"])
        try:
            r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h["delivery"])
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "role_forbidden")
        finally:
            self._set_perms("delivery")

    def test_lookup_rejects_foreign_branch_param(self):
        # a branch-2 pharmacist cannot ask for branch-1 stock through the lookup
        r = self.c.get(f"/api/medicines/barcode/{BARCODE}?branch_id=1", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "branch_forbidden")

    def test_lookup_without_branch_param_is_narrowed_to_own_branch(self):
        # the router guard pins the request to the caller's branch; no cross-branch quantities
        r = self.c.get(f"/api/medicines/barcode/{BARCODE}", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 200, r.text)
        batches = r.json().get("batches", [])
        for b in batches:
            self.assertNotEqual(b.get("branch_id"), 1, "other branch's batches must not leak")


if __name__ == "__main__":
    unittest.main()
