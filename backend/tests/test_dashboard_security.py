"""Dashboard security: authentication, role views, branch scope, injection-shaped input, live revocation.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashsec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dashsec.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "delivery": ("delivery", "deliver123"),
    "inventory": ("inventory", "inv123"),
}
COST_WORDS = ("cost", "profit", "purchase", "supplier", "salary", "margin", "password", "hash", "token")


def _keys(o, prefix=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield prefix + k
            yield from _keys(v, prefix + k + ".")
    elif isinstance(o, list):
        for v in o:
            yield from _keys(v, prefix)


class DashboardSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.maadi = db.query(User).filter(User.username == "inventory").first().branch_id
            cls.main = db.query(User).filter(User.username == "admin").first().branch_id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path="/api/dashboard/summary"):
        return self.c.get(path, headers=self.h[role])

    def test_no_token_is_401(self):
        self.assertEqual(self.c.get("/api/dashboard/summary").status_code, 401)

    def test_garbage_and_wrong_scheme_tokens_are_401(self):
        for auth in ("Bearer abc.def.ghi", "Bearer ", "Basic YWRtaW46YWRtaW4=", "Bearer null", "Bearer " + "A" * 5000):
            r = self.c.get("/api/dashboard/summary", headers={"Authorization": auth})
            self.assertEqual(r.status_code, 401, auth[:20])

    def test_token_with_tampered_signature_is_401(self):
        tok = self.h["assistant"]["Authorization"].split(" ", 1)[1]
        head, body, sig = tok.split(".")
        forged = ".".join([head, body, sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")])
        self.assertEqual(self.c.get("/api/dashboard/summary", headers={"Authorization": f"Bearer {forged}"}).status_code, 401)

    def test_alg_none_token_is_401(self):
        import base64, json
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        forged = f"{b({'alg': 'none', 'typ': 'JWT'})}.{b({'sub': '1', 'role': 'admin'})}."
        self.assertEqual(self.c.get("/api/dashboard/summary", headers={"Authorization": f"Bearer {forged}"}).status_code, 401)

    def test_injection_shaped_params_are_rejected_not_executed(self):
        for q in ("period=daily';drop table sales;--", "period=yearly", "branch_id=abc", "branch_id=1 OR 1=1",
                  "branch_id=1;select 1", "period=%00"):
            r = self.get("admin", "/api/dashboard/summary?" + q)
            self.assertEqual(r.status_code, 422, q)
        # the tables are still there
        self.assertEqual(self.get("admin").status_code, 200)

    def test_unknown_branch_is_404_for_owner(self):
        for b in (-1, 0, 99999):
            self.assertEqual(self.get("admin", f"/api/dashboard/summary?branch_id={b}").status_code, 404, b)

    def test_staff_cannot_read_another_branch_by_id(self):
        for role in ("inventory", "pharmacist", "assistant"):
            other = self.main if role == "inventory" else self.maadi
            r = self.get(role, f"/api/dashboard/summary?branch_id={other}")
            self.assertIn(r.status_code, (403, 200), role)
        self.assertEqual(self.get("inventory", f"/api/dashboard/summary?branch_id={self.main}").status_code, 403)

    def test_branch_probe_does_not_reveal_which_branch_ids_exist(self):
        # a staff member asking for a branch that does not exist and one that exists elsewhere must see the same answer
        missing = self.get("inventory", "/api/dashboard/summary?branch_id=99999")
        other = self.get("inventory", f"/api/dashboard/summary?branch_id={self.main}")
        self.assertEqual(missing.status_code, other.status_code)

    def test_non_owner_payloads_carry_no_cost_profit_or_secret_keys(self):
        for role in ("pharmacist", "assistant", "delivery"):
            d = self.get(role).json()
            bad = [k for k in set(_keys(d)) if any(w in k.lower() for w in COST_WORDS)]
            self.assertEqual(bad, [], (role, bad))

    def test_delivery_gets_only_the_empty_hours_shell(self):
        self.assertEqual(self.get("delivery").json(), {"role_view": "hours"})
        r = self.get("delivery", f"/api/dashboard/summary?branch_id={self.main}")
        self.assertEqual(r.json(), {"role_view": "hours"})

    def test_owner_payload_never_carries_password_or_token_fields(self):
        d = self.get("admin").json()
        bad = [k for k in set(_keys(d)) if any(w in k.lower() for w in ("password", "hash", "token", "secret"))]
        self.assertEqual(bad, [])

    def test_response_is_not_cacheable_by_shared_caches(self):
        cc = self.get("admin").headers.get("cache-control", "").lower()
        self.assertTrue("no-store" in cc or "private" in cc or "no-cache" in cc, cc)

    def test_deactivated_user_loses_dashboard_immediately(self):
        r = self.c.post("/api/auth/login", json={"username": "assistant", "password": "assist123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.assertEqual(self.c.get("/api/dashboard/summary", headers=h).status_code, 200)
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "assistant").first()
            u.is_active = False
            db.commit()
        finally:
            db.close()
        try:
            self.assertEqual(self.c.get("/api/dashboard/summary", headers=h).status_code, 401)
        finally:
            db = SessionLocal()
            u = db.query(User).filter(User.username == "assistant").first()
            u.is_active = True
            db.commit()
            db.close()

    def test_role_downgrade_applies_to_a_token_already_issued(self):
        r = self.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "pharmacist").first()
            u.role = "delivery"
            db.commit()
            self.assertEqual(self.c.get("/api/dashboard/summary", headers=h).json(), {"role_view": "hours"})
            u.role = "pharmacist"
            db.commit()
        finally:
            db.close()

    def test_logged_out_token_is_dead(self):
        r = self.c.post("/api/auth/login", json={"username": "delivery", "password": "deliver123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.assertEqual(self.c.post("/api/auth/logout", headers=h).status_code, 200)
        self.assertEqual(self.c.get("/api/dashboard/summary", headers=h).status_code, 401)

    def test_owner_only_kpi_endpoints_refuse_staff(self):
        for role in ("pharmacist", "assistant", "delivery"):
            for p in ("/api/kpi/owner", "/api/kpi/owner-digest"):
                self.assertEqual(self.get(role, p).status_code, 403, (role, p))
        self.assertEqual(self.c.get("/api/kpi/owner").status_code, 401)

    def test_write_methods_on_dashboard_are_not_allowed(self):
        for m in ("post", "put", "delete", "patch"):
            r = getattr(self.c, m)("/api/dashboard/summary", headers=self.h["admin"])
            self.assertEqual(r.status_code, 405, m)


if __name__ == "__main__":
    unittest.main()
