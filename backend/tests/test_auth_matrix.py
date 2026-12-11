"""Every route in the OpenAPI schema refuses a request with no token or a bad token.

Walks app.openapi() so a new endpoint that forgets its auth dependency fails here without anyone
writing a test for it. PUBLIC lists the routes that are meant to be open; adding to it is a
security decision. Isolated DB.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_authmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'am.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PUBLIC = {
    ("POST", "/api/auth/login"),
    ("GET", "/api/health"),
    # first-run wizard: open only while the database has no users; bootstrap answers 409 afterwards
    # (checked by test_bootstrap_is_locked_once_a_user_exists below)
    ("GET", "/api/setup/state"),
    ("POST", "/api/setup/bootstrap"),
    # first-run restore: open only while the database has no users; every route answers 409 afterwards
    # (covered by the setup-restore tests)
    ("GET", "/api/setup/backups"),
    ("POST", "/api/setup/restore-upload"),
    ("POST", "/api/setup/restore/{filename}"),
    # support-drop receiver: 404 unless the inbox env var is set; enabled, it only stores a bundle
    ("POST", "/api/diagnostics/inbox"),
    # page crash report: 204 and nothing at all unless error reporting is on (PHARMACORE_SENTRY_DSN); it stores
    # nothing, is size-capped and rate-limited. Open because the page can crash on the login screen.
    ("POST", "/api/monitoring/client-event"),
}
# no GET path is open on purpose any more: the medicine box photo used to be, and it let an
# anonymous walk of /api/medicines/1..N/image count the catalogue. It needs a session now.
PUBLIC_PREFIXES_GET: tuple[str, ...] = ()
METHODS = ("get", "post", "put", "patch", "delete")


def concrete(path):
    return re.sub(r"\{[^}]+\}", "1", path)


class AuthMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def routes(self):
        for path, ops in app.openapi()["paths"].items():
            # /api/_test/ routes are added by other test modules when the whole suite shares one process;
            # they are not part of the shipped app
            if not path.startswith("/api/") or path.startswith("/api/_test/"):
                continue
            for m in METHODS:
                if m in ops:
                    yield m.upper(), path

    def test_schema_is_big_enough_to_mean_something(self):
        self.assertGreater(len(list(self.routes())), 150)

    def test_no_token_is_refused_everywhere_except_the_public_list(self):
        open_routes = []
        for method, path in self.routes():
            if (method, path) in PUBLIC or (method == "GET" and path in PUBLIC_PREFIXES_GET):
                continue
            r = self.c.request(method, concrete(path), json={} if method != "GET" else None)
            if r.status_code not in (401, 403):
                open_routes.append(f"{method} {path} -> {r.status_code}")
        self.assertEqual(open_routes, [], "routes that answer without a login:\n" + "\n".join(open_routes))

    def test_bad_token_is_refused_everywhere_except_the_public_list(self):
        h = {"Authorization": "Bearer not-a-real-token"}
        open_routes = []
        for method, path in self.routes():
            if (method, path) in PUBLIC or (method == "GET" and path in PUBLIC_PREFIXES_GET):
                continue
            r = self.c.request(method, concrete(path), json={} if method != "GET" else None, headers=h)
            if r.status_code not in (401, 403):
                open_routes.append(f"{method} {path} -> {r.status_code}")
        self.assertEqual(open_routes, [], "routes that accept a forged token:\n" + "\n".join(open_routes))

    def test_bootstrap_is_locked_once_a_user_exists(self):
        from app.models import User
        db = SessionLocal()
        try:
            before = db.query(User).count()
        finally:
            db.close()
        self.assertGreater(before, 0)
        body = {"pharmacy_name_ar": "ص", "pharmacy_name_en": "P", "branch_name_ar": "ف", "branch_name_en": "B",
                "owner_username": "intruder", "owner_full_name_ar": "م", "owner_full_name_en": "I", "owner_password": "intruder-pass-1"}
        r = self.c.post("/api/setup/bootstrap", json=body)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.c.get("/api/setup/state").json()["needs_setup"], False)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "intruder", "password": "intruder-pass-1"}).status_code, 401)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(User).count(), before)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
