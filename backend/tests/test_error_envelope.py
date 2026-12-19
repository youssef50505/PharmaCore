"""The single API error envelope: every error answers {"detail", "code", "request_id"} (+ "errors" on 422),
the code is stable and machine-readable, and the code table, the raise sites and the docs agree."""
import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_envelope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'envelope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.error_codes import SPECIFIC_CODES, STATUS_CODES, code_for  # noqa: E402
from app.core.errors import ApiError, error_body  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

APP_DIR = Path(__file__).resolve().parent.parent / "app"
DOC = Path(__file__).resolve().parent.parent.parent / "docs" / "architecture" / "api-overview.md"
AR = {"X-UI-Lang": "ar"}


def _api_error_literals():
    """(file, line, status, code) for every ApiError(<int>, "<code>", ...) call in the app."""
    found = []
    for py in APP_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ApiError" and len(node.args) >= 2:
                status, code = node.args[0], node.args[1]
                if isinstance(status, ast.Constant) and isinstance(code, ast.Constant):
                    found.append((py.name, node.lineno, status.value, code.value))
    return found


class CodeResolutionTests(unittest.TestCase):
    def test_machine_token_detail_is_its_own_code(self):
        self.assertEqual(code_for(409, "session_locked"), "session_locked")
        self.assertEqual(code_for(409, "reason_required: the drawer does not match, write the reason."), "reason_required")

    def test_sentence_detail_falls_back_to_the_status_code(self):
        self.assertEqual(code_for(404, "Shift not found."), "not_found")
        self.assertEqual(code_for(403, "Permission denied."), "forbidden")
        self.assertEqual(code_for(418, "I am a teapot."), "client_error")
        self.assertEqual(code_for(599, "Boom happened."), "server_error")

    def test_catalog_import_dict_detail_keeps_its_code(self):
        self.assertEqual(code_for(400, {"code": "bad_header", "message": "x"}), "bad_header")

    def test_error_body_shape(self):
        body = error_body(409, "x", "custom_code", extra_field=1)
        self.assertEqual(set(body), {"detail", "code", "request_id", "extra_field"})
        self.assertEqual(body["code"], "custom_code")

    def test_api_error_is_an_http_exception(self):
        from fastapi import HTTPException

        exc = ApiError(404, "shift_not_found", "Shift not found.")
        self.assertIsInstance(exc, HTTPException)
        self.assertEqual((exc.status_code, exc.code, exc.detail), (404, "shift_not_found", "Shift not found."))
        self.assertEqual(ApiError(400, "x").detail, "x")


class CodeTableTests(unittest.TestCase):
    def test_every_raised_code_is_in_the_table(self):
        unknown = sorted({f"{f}:{ln} {code}" for f, ln, _s, code in _api_error_literals() if code not in SPECIFIC_CODES})
        self.assertEqual(unknown, [], "add these codes to app/core/error_codes.py SPECIFIC_CODES")

    def test_codes_are_snake_case_and_do_not_shadow_status_defaults_by_accident(self):
        for code in SPECIFIC_CODES:
            self.assertRegex(code, r"^[a-z][a-z0-9_]*$")
        for status, code in STATUS_CODES.items():
            self.assertRegex(code, r"^[a-z][a-z0-9_]*$", status)

    def test_docs_list_every_code(self):
        text = DOC.read_text(encoding="utf-8")
        missing = sorted(c for c in SPECIFIC_CODES if f"`{c}`" not in text)
        self.assertEqual(missing, [], f"document these codes in {DOC.name}")
        for code in STATUS_CODES.values():
            self.assertIn(f"`{code}`", text)

    def test_the_code_table_has_no_duplicate_keys(self):
        """A repeated key silently overwrites the first definition (purchasing_forbidden sat in the table twice)."""
        tree = ast.parse((APP_DIR / "core" / "error_codes.py").read_text(encoding="utf-8"))
        for node in (n for n in ast.walk(tree) if isinstance(n, ast.AnnAssign)):
            if isinstance(node.value, ast.Dict) and getattr(node.target, "id", "") in ("SPECIFIC_CODES", "STATUS_CODES"):
                keys = [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
                dupes = sorted({k for k in keys if keys.count(k) > 1})
                self.assertEqual(dupes, [], f"duplicate keys in {node.target.id}")

    def test_no_service_module_raises_a_bare_http_exception(self):
        """Business rules live in *_service.py / shift_*.py / cash_out.py and raise ApiError with a code."""
        offenders = []
        scanned = 0
        for py in (APP_DIR / "modules").rglob("*.py"):
            if "api" in py.parts:
                continue
            if py.name.endswith("_service.py") or py.name in {"shift_lifecycle.py", "shift_read_model.py", "cash_out.py"}:
                scanned += 1
                if re.search(r"raise HTTPException", py.read_text(encoding="utf-8")):
                    offenders.append(py.name)
        # a scan that read nothing proves nothing: the module tree is where the business rules live
        self.assertGreaterEqual(scanned, 40, "the scan found no service modules to read")
        self.assertEqual(offenders, [])


class EnvelopeOverHttpTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _check(self, r, status, code):
        self.assertEqual(r.status_code, status, r.text)
        body = r.json()
        self.assertEqual(body["code"], code, body)
        self.assertIn("detail", body)
        self.assertEqual(body["request_id"], r.headers["x-request-id"])
        return body

    def test_unknown_route(self):
        self._check(self.c.get("/api/no-such-endpoint"), 404, "not_found")

    def test_missing_token(self):
        self._check(self.c.get("/api/shifts"), 401, "authentication_required")

    def test_validation_has_code_and_field_errors(self):
        body = self._check(self.c.post("/api/auth/login", json={"username": "admin"}), 422, "validation_error")
        self.assertTrue(body["errors"])
        self.assertIn("field", body["errors"][0])

    def test_wrong_password_has_its_own_code(self):
        self._check(self.c.post("/api/auth/login", json={"username": "admin", "password": "nope-nope"}), 401, "invalid_credentials")

    def test_service_raises_explicit_codes(self):
        body = self._check(self.c.post("/api/shifts/999999/close", json={"counted_cash": 1}, headers=self.h), 404, "shift_not_found")
        self.assertEqual(body["detail"], "Shift not found.")  # wording unchanged for existing clients
        self._check(self.c.get("/api/suppliers/999999/statement", headers=self.h), 404, "supplier_not_found")
        self._check(self.c.post("/api/purchases/999999/cancel", headers=self.h), 404, "purchase_order_not_found")
        self._check(self.c.post("/api/sales", json={"branch_id": 1, "items": [], "payment_method": "cash", "amount_paid": 0}, headers=self.h), 400, "sale_cart_empty")

    def test_code_is_language_independent(self):
        en = self.c.post("/api/shifts/999999/close", json={"counted_cash": 1}, headers=self.h)
        ar = self.c.post("/api/shifts/999999/close", json={"counted_cash": 1}, headers={**self.h, **AR})
        self.assertEqual(en.json()["code"], ar.json()["code"])
        self.assertNotEqual(en.json()["detail"], ar.json()["detail"])

    def test_machine_detail_keeps_wire_value_and_code(self):
        r = self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 5}, headers=self.h)
        body = self._check(r, 409, "reason_required")
        self.assertTrue(body["detail"].startswith("reason_required"))
        again = self.c.post("/api/shifts/open", json={"opening_cash": 1}, headers=self.h)
        self._check(again, 400, "shift_already_open")


if __name__ == "__main__":
    unittest.main()
