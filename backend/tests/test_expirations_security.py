"""Expirations page security matrix: role gates, page deny/grant enforcement (including the
expired-stock PDF/Excel export, which is the page's own data), cross-branch scoping and IDOR
on batch ids. Runs on the seeded demo data like the other permission-matrix tests."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expsec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expsec.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),      # branch 1
    "assistant": ("assistant", "assist123"),        # branch 1
    "cashier": ("cashier", "cash123"),              # assistant role, branch 1
    "delivery": ("delivery", "deliver123"),         # branch 1
    "pharmacist_b2": ("inventory", "inv123"),       # pharmacist role, branch 2 (Maadi)
}


class ExpirationsSecurity(unittest.TestCase):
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

    def _rows(self, payload):
        b = payload["buckets"]
        return b["expired"] + b["critical_30"] + b["warning_90"] + b["safe"]

    def _some_batch_id(self, headers, branch_id=None):
        qs = f"?branch_id={branch_id}" if branch_id else ""
        r = self.c.get(f"/api/expirations{qs}", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        rows = self._rows(r.json())
        self.assertTrue(rows, "seed should have expiring batches")
        return rows[0]["id"]

    def test_role_matrix_read(self):
        for role in ("admin", "pharmacist", "pharmacist_b2"):
            self.assertEqual(self.c.get("/api/expirations", headers=self.h[role]).status_code, 200, role)
        for role in ("assistant", "cashier", "delivery"):
            r = self.c.get("/api/expirations", headers=self.h[role])
            self.assertEqual(r.status_code, 403, role)
            self.assertEqual(r.json()["code"], "page_forbidden", role)

    def test_disposal_action_role_gate(self):
        batch_id = self._some_batch_id(self.h["admin"])
        for role in ("assistant", "cashier", "delivery"):
            r = self.c.post(f"/api/expirations/{batch_id}/action?action=dispose", headers=self.h[role])
            self.assertEqual(r.status_code, 403, role)
            self.assertEqual(r.json()["code"], "role_forbidden", role)

    def test_granted_page_still_cannot_dispose(self):
        # the page override opens the read, not the write: disposal stays pharmacist/owner only
        self._set_perms("assistant", allow=["page:expirations"])
        try:
            self.assertEqual(self.c.get("/api/expirations", headers=self.h["assistant"]).status_code, 200)
            batch_id = self._some_batch_id(self.h["admin"])
            r = self.c.post(f"/api/expirations/{batch_id}/action?action=dispose", headers=self.h["assistant"])
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "role_forbidden")
        finally:
            self._set_perms("assistant")

    def test_page_deny_closes_api_action_and_export(self):
        self._set_perms("pharmacist", deny=["page:expirations"])
        try:
            h = self.h["pharmacist"]
            r = self.c.get("/api/expirations", headers=h)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "page_forbidden")
            batch_id = self._some_batch_id(self.h["admin"])
            r = self.c.post(f"/api/expirations/{batch_id}/action?action=dispose", headers=h)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "page_forbidden")
            # the export is the same page's data: the deny must hold there too
            r = self.c.get("/api/reports/export?report_type=expired&fmt=pdf", headers=h)
            self.assertEqual(r.status_code, 403, "denied page still exported")
            self.assertEqual(r.json()["code"], "page_forbidden")
        finally:
            self._set_perms("pharmacist")
        # and with the page back, the export works again
        r = self.c.get("/api/reports/export?report_type=expired&fmt=pdf", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text[:200])

    def test_export_role_gate_without_grant(self):
        for role in ("assistant", "delivery"):
            r = self.c.get("/api/reports/export?report_type=expired&fmt=pdf", headers=self.h[role])
            self.assertEqual(r.status_code, 403, role)

    def test_cross_branch_list_scoped_and_param_blocked(self):
        r = self.c.get("/api/expirations", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 200)
        branches = {b.get("branch_name_en") for b in self._rows(r.json())}
        self.assertEqual(branches, {"Maadi Branch"}, branches)
        r = self.c.get("/api/expirations?branch_id=1", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "branch_forbidden")

    def test_idor_on_batch_ids(self):
        # another branch's batch id answers 404, not 403: no existence oracle
        b1 = self._some_batch_id(self.h["admin"], branch_id=1)
        r = self.c.post(f"/api/expirations/{b1}/action?action=dispose", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "batch_not_found")
        r = self.c.post("/api/expirations/99999999/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 404)

    def test_dispose_then_redispose_rejected(self):
        b2 = self._some_batch_id(self.h["admin"], branch_id=2)
        r = self.c.post(f"/api/expirations/{b2}/action?action=dispose&reason=sec-test", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/expirations/{b2}/action?action=dispose", headers=self.h["pharmacist_b2"])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "batch_empty")


if __name__ == "__main__":
    unittest.main()
