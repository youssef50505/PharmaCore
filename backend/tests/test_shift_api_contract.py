"""API contract for the shifts and cash-drawer endpoints (the shifts page).

Pins the wire contract every client relies on:
  * status codes for each business refusal (400/403/404/409/422),
  * the single error envelope {"detail", "code", "request_id"} (+ "errors" on 422),
  * every emitted `code` is a documented token from app/core/error_codes.py,
  * validation bounds on the request bodies and the list pagination,
  * idempotency: the Idempotency-Key middleware on cash-out, and the app-level
    double-submit guards on close and cash-out.

Behavior under test is the current one; a change here means the contract changed on purpose.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_scontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.error_codes import SPECIFIC_CODES, STATUS_CODES  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CashOutRequest, Expense, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),  # assistant role: works shifts, may not touch drawer money
}
KNOWN_CODES = set(SPECIFIC_CODES) | set(STATUS_CODES.values())


class ShiftApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for model in (CashOutRequest, ShiftMember, Shift, Register, Expense):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (user, password) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, f"login of {user} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        me = cls.c.get("/api/auth/me", headers=cls.h["pharmacist"]).json()
        cls.pharmacist_id = me["id"] if "id" in me else me["user"]["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # every test starts with no open shift, no drawer rows and only the implicit "Main" drawer
        db = SessionLocal()
        try:
            for model in (CashOutRequest, ShiftCorrection, ShiftHandover, ShiftMember, Shift, Expense, Register):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()

    def call(self, role, method, path, body=None, headers=None):
        h = dict(self.h[role])
        if headers:
            h.update(headers)
        return self.c.request(method, path, json=body, headers=h)

    # -- helpers ---------------------------------------------------------------

    def assert_envelope(self, resp, status, code=None):
        self.assertEqual(resp.status_code, status, f"{resp.request.method} {resp.request.url.path}: {resp.text[:300]}")
        body = resp.json()
        for key in ("detail", "code", "request_id"):
            self.assertIn(key, body, f"envelope misses {key}: {body}")
        self.assertIn(body["code"], KNOWN_CODES, f"undocumented code {body['code']}")
        if code is not None:
            self.assertEqual(body["code"], code, body)
        return body

    def assert_422(self, resp, field=None):
        body = self.assert_envelope(resp, 422, "validation_error")
        self.assertIsInstance(body.get("errors"), list)
        self.assertTrue(body["errors"], "422 envelope must list the failing fields")
        for item in body["errors"]:
            self.assertIn("field", item)
            self.assertIn("type", item)
            self.assertIn("message", item)
        if field is not None:
            self.assertIn(field, [e["field"] for e in body["errors"]], body["errors"])
        return body

    def open_shift(self, role="admin", **kwargs):
        payload = {"opening_cash": 1000}
        payload.update(kwargs)
        r = self.call(role, "POST", "/api/shifts/open", payload)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def expected_cash(self, shift_id, role="admin"):
        """The owner's figure for the drawer right now (demo seed money may move in the window)."""
        r = self.call(role, "GET", f"/api/shifts/current")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["shift"]["figures"]["expected_cash"]

    def close_ok(self, shift_id, role="admin"):
        """Close a shift with the exact drawer figure, so seed money in the window never trips the count."""
        counted = self.expected_cash(shift_id, role=role)
        r = self.call(role, "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted})
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def closed_shift(self, role="admin"):
        shift_id = self.open_shift(role=role)
        self.close_ok(shift_id, role=role)
        return shift_id

    # -- 401: every endpoint refuses an anonymous caller with the envelope -----

    def test_anonymous_gets_401_envelope(self):
        for method, path in [
            ("GET", "/api/shifts/current"), ("GET", "/api/shifts"), ("POST", "/api/shifts/open"),
            ("POST", "/api/shifts/1/close"), ("GET", "/api/shifts/1/summary"),
            ("GET", "/api/shifts/1/corrections"), ("POST", "/api/shifts/1/corrections"),
            ("POST", "/api/shifts/1/reopen"), ("POST", "/api/shifts/1/handover"),
            ("POST", "/api/shifts/1/cash-out"), ("DELETE", "/api/shifts/1/cash-out/1"),
            ("GET", "/api/shifts/1/cash-out-requests"),
            ("POST", "/api/cash-out-requests/1/approve"), ("POST", "/api/cash-out-requests/1/reject"),
            ("DELETE", "/api/cash-out-requests/1"),
            ("GET", "/api/registers"), ("POST", "/api/registers"),
            ("GET", "/api/finance/daily-closing"), ("GET", "/api/finance/daily-closing/export"),
        ]:
            r = self.c.request(method, path, json={})
            body = self.assert_envelope(r, 401)
            self.assertEqual(body["code"], "authentication_required", f"{method} {path}")

    # -- 404 + 403 on the money endpoints ---------------------------------------

    def test_unknown_shift_is_404_shift_not_found(self):
        for method, path, body in [
            ("POST", "/api/shifts/999999/close", {"counted_cash": 1}),
            ("GET", "/api/shifts/999999/summary", None),
            ("GET", "/api/shifts/999999/corrections", None),
            ("POST", "/api/shifts/999999/corrections", {"adjustment_amount": 5, "reason": "lost coins"}),
            ("POST", "/api/shifts/999999/reopen", {"reason": "counted wrong"}),
            ("POST", "/api/shifts/999999/handover", {"to_user_id": 1, "counted_cash": 1}),
            ("POST", "/api/shifts/999999/cash-out", {"description": "electricity", "amount": 10}),
            ("GET", "/api/shifts/999999/cash-out-requests", None),
        ]:
            r = self.call("admin", method, path, body)
            self.assert_envelope(r, 404, "shift_not_found")

    def test_unknown_cash_out_request_is_404(self):
        for method, path, body in [
            ("POST", "/api/cash-out-requests/999999/approve", None),
            ("POST", "/api/cash-out-requests/999999/reject", {"note": "not justified"}),
            ("DELETE", "/api/cash-out-requests/999999", None),
        ]:
            r = self.call("admin", method, path, body)
            self.assert_envelope(r, 404, "cash_out_request_not_found")

    def test_void_with_mismatched_ids_is_404_record_not_found(self):
        shift_id = self.open_shift()
        r = self.call("admin", "DELETE", f"/api/shifts/{shift_id}/cash-out/999999")
        self.assert_envelope(r, 404, "record_not_found")

    def test_role_refusals_carry_the_documented_codes(self):
        shift_id = self.open_shift()
        # an assistant works shifts but may not record drawer payments
        r = self.call("cashier", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "electricity", "amount": 10})
        self.assert_envelope(r, 403, "drawer_forbidden")
        self.close_ok(shift_id)
        # owner-only operations
        closed = self.closed_shift()
        # pharmacists print the redacted shift summary (TC-SH-053); cashiers are still refused
        r = self.call("pharmacist", "GET", f"/api/shifts/{closed}/summary")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("cashier", "GET", f"/api/shifts/{closed}/summary")
        self.assert_envelope(r, 403, "shift_owner_only")
        r = self.call("pharmacist", "POST", f"/api/shifts/{closed}/reopen", {"reason": "counted wrong"})
        self.assert_envelope(r, 403, "shift_owner_only")
        r = self.call("pharmacist", "POST", f"/api/shifts/{closed}/corrections",
                      {"adjustment_amount": 5, "reason": "lost coins"})
        self.assert_envelope(r, 403, "shift_owner_only")
        r = self.call("cashier", "GET", f"/api/shifts/{closed}/corrections")
        self.assert_envelope(r, 403, "shift_corrections_forbidden")
        r = self.call("pharmacist", "POST", "/api/registers", {"name": "Forbidden Drawer"})
        self.assert_envelope(r, 403, "register_forbidden")
        # owner-only daily closing
        r = self.call("cashier", "GET", "/api/finance/daily-closing")
        self.assert_envelope(r, 403, "report_owner_only")

    # -- 422 validation ---------------------------------------------------------

    def test_body_validation_is_a_422_envelope(self):
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": -5})
        self.assert_422(r, "opening_cash")
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": "lots"})
        self.assert_422(r, "opening_cash")
        shift_id = self.open_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {})
        self.assert_422(r, "counted_cash")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": -1})
        self.assert_422(r, "counted_cash")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/handover", {"counted_cash": 100})
        self.assert_422(r, "to_user_id")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "electricity", "amount": 0})
        self.assert_422(r, "amount")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "ab", "amount": 10})
        self.assert_422(r, "description")
        self.close_ok(shift_id)
        closed = self.closed_shift()
        r = self.call("admin", "POST", f"/api/shifts/{closed}/reopen", {"reason": "no"})
        self.assert_422(r, "reason")
        r = self.call("admin", "POST", f"/api/shifts/{closed}/corrections",
                      {"adjustment_amount": 5, "reason": "x"})
        self.assert_422(r, "reason")
        r = self.call("admin", "POST", "/api/registers", {"name": ""})
        self.assert_422(r, "name")

    def test_query_validation_limit_and_export_format(self):
        r = self.call("admin", "GET", "/api/shifts?limit=0")
        self.assert_422(r, "limit")
        r = self.call("admin", "GET", "/api/shifts?limit=201")
        self.assert_422(r, "limit")
        r = self.call("admin", "GET", "/api/shifts?limit=many")
        self.assert_422(r, "limit")
        r = self.call("admin", "GET", "/api/finance/daily-closing/export?fmt=csv")
        self.assert_422(r, "fmt")
        r = self.call("admin", "GET", "/api/finance/daily-closing/export?lang=fr")
        self.assert_422(r, "lang")
        r = self.call("admin", "GET", "/api/finance/daily-closing?day=not-a-date")
        self.assert_422(r, "day")

    def test_path_validation_shift_id_must_be_an_int(self):
        r = self.call("admin", "POST", "/api/shifts/abc/close", {"counted_cash": 1})
        self.assert_422(r, "shift_id")

    # -- 400/409 business codes ---------------------------------------------------

    def test_open_shift_business_codes(self):
        self.open_shift()
        # second open on the same drawer
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 500})
        self.assert_envelope(r, 400, "shift_already_open")
        # a drawer the branch does not have
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 500, "register_id": 424242})
        self.assert_envelope(r, 404, "register_not_found")

    def test_two_drawers_make_the_register_choice_mandatory(self):
        self.closed_shift()  # a first shift materializes the implicit "Main" drawer
        r = self.call("admin", "POST", "/api/registers", {"name": "Window Two"})
        self.assertEqual(r.status_code, 200, r.text)
        reg2 = r.json()["id"]
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 100})
        self.assert_envelope(r, 400, "register_required")
        # naming the drawer opens it
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 100, "register_id": reg2})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        self.assertEqual(r.json()["register_id"], reg2)
        self.close_ok(shift_id)
        # the drawer list shows both and no open shift
        r = self.call("admin", "GET", "/api/registers")
        self.assertEqual(r.status_code, 200, r.text)
        names = [x["name"] for x in r.json()]
        self.assertIn("Window Two", names)
        # duplicate drawer name
        r = self.call("admin", "POST", "/api/registers", {"name": "Window Two"})
        self.assert_envelope(r, 409, "register_name_taken")
        # a blank-only name passes min_length but the service trims it away
        r = self.call("admin", "POST", "/api/registers", {"name": "   "})
        self.assert_envelope(r, 400, "register_name_required")

    def test_close_requires_a_reason_when_the_count_differs(self):
        shift_id = self.open_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": 900})
        self.assert_envelope(r, 409, "reason_required")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/close",
                      {"counted_cash": 900, "difference_reason": "paid the delivery run from the drawer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "closed")

    def test_close_double_submit_replays_only_the_same_count(self):
        shift_id = self.open_shift()
        counted = self.expected_cash(shift_id)
        r1 = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted})
        self.assertEqual(r1.status_code, 200, r1.text)
        # the same closer sending the same count again is a double-click: the slip comes back, not an error
        r2 = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["status"], "closed")
        # a different count on a closed shift is a real error
        r3 = self.call("admin", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted + 500})
        self.assert_envelope(r3, 400, "shift_closed")

    def test_handover_codes(self):
        shift_id = self.open_shift()
        counted = self.expected_cash(shift_id)
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/handover",
                      {"to_user_id": self.pharmacist_id, "counted_cash": counted})
        self.assertEqual(r.status_code, 200, r.text)
        # handing to yourself
        me = self.c.get("/api/auth/me", headers=self.h["admin"]).json()
        admin_id = me["id"] if "id" in me else me["user"]["id"]
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/handover",
                      {"to_user_id": admin_id, "counted_cash": counted})
        self.assert_envelope(r, 400, "handover_same_user")
        # unknown person
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/handover",
                      {"to_user_id": 424242, "counted_cash": counted})
        self.assert_envelope(r, 400, "staff_not_found")
        # the cashier is not responsible for this drawer
        r = self.call("cashier", "POST", f"/api/shifts/{shift_id}/handover",
                      {"to_user_id": self.pharmacist_id, "counted_cash": counted})
        self.assert_envelope(r, 403, "drawer_not_responsible")
        self.close_ok(shift_id)

    def test_cash_out_codes(self):
        shift_id = self.open_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "electricity", "amount": 10, "category": "gold"})
        self.assert_envelope(r, 400, "cash_out_category_invalid")
        # an amount that rounds to nothing is refused, not stored as 0.00
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "rounding dust", "amount": 0.004})
        self.assert_envelope(r, 400, "amount_too_small")
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "electricity bill", "amount": 50})
        self.assertEqual(r.status_code, 200, r.text)
        expense_id = r.json()["id"]
        # only the recorder or the owner may void it
        r = self.call("pharmacist", "DELETE", f"/api/shifts/{shift_id}/cash-out/{expense_id}")
        self.assert_envelope(r, 403, "cash_out_cancel_forbidden")
        r = self.call("admin", "DELETE", f"/api/shifts/{shift_id}/cash-out/{expense_id}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        self.close_ok(shift_id)
        # nothing moves on a closed shift
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "late payment", "amount": 10})
        self.assert_envelope(r, 400, "shift_closed")

    def test_cash_out_request_flow_codes(self):
        # pharmacist is above the owner threshold (default 200): the payment waits for approval.
        # The pharmacist opens the drawer, because cash only leaves the drawer the caller holds (D102).
        shift_id = self.open_shift("pharmacist")
        r = self.call("pharmacist", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "big maintenance bill", "amount": 500})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["pending"], r.json())
        req_id = r.json()["request_id"]
        # the pharmacist may not decide
        r = self.call("pharmacist", "POST", f"/api/cash-out-requests/{req_id}/approve")
        self.assert_envelope(r, 403, "cash_out_decide_forbidden")
        r = self.call("pharmacist", "POST", f"/api/cash-out-requests/{req_id}/reject", {"note": "not now"})
        self.assert_envelope(r, 403, "cash_out_decide_forbidden")
        # reject needs a written note
        r = self.call("admin", "POST", f"/api/cash-out-requests/{req_id}/reject", {"note": ""})
        self.assert_422(r, "note")
        r = self.call("admin", "POST", f"/api/cash-out-requests/{req_id}/reject", {"note": "not justified"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "rejected")
        # a decided request cannot be decided again
        r = self.call("admin", "POST", f"/api/cash-out-requests/{req_id}/approve")
        self.assert_envelope(r, 400, "cash_out_request_decided")
        # approve flow
        r = self.call("pharmacist", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "second big bill", "amount": 700})
        self.assertTrue(r.json()["pending"], r.json())
        req2 = r.json()["request_id"]
        r = self.call("admin", "POST", f"/api/cash-out-requests/{req2}/approve", {"note": "ok"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "approved")
        self.assertTrue(r.json()["expense_id"])
        r = self.call("admin", "POST", f"/api/cash-out-requests/{req2}/reject", {"note": "too late"})
        self.assert_envelope(r, 400, "cash_out_request_decided")
        # cancel flow: a third request, cancelled by its requester
        r = self.call("pharmacist", "POST", f"/api/shifts/{shift_id}/cash-out",
                      {"description": "third big bill", "amount": 900})
        req3 = r.json()["request_id"]
        r = self.call("pharmacist", "DELETE", f"/api/cash-out-requests/{req3}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        # the owner closes the pharmacist's drawer deliberately, with a written reason (as the drawer rule requires)
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/close",
                      {"counted_cash": self.expected_cash(shift_id), "close_reason": "counted by the owner for the contract test"})
        self.assertEqual(r.status_code, 200, r.text)

    # -- corrections -----------------------------------------------------------

    def test_correction_codes(self):
        open_id = self.open_shift()
        r = self.call("admin", "POST", f"/api/shifts/{open_id}/corrections",
                      {"adjustment_amount": 5, "reason": "too early"})
        self.assert_envelope(r, 400, "shift_not_closed")
        self.close_ok(open_id)
        r = self.call("admin", "POST", f"/api/shifts/{open_id}/corrections",
                      {"correction_type": "magic", "adjustment_amount": 5, "reason": "bad type"})
        self.assert_envelope(r, 400, "correction_type_invalid")
        r = self.call("admin", "GET", f"/api/shifts/{open_id}/corrections")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("corrections", r.json())
        self.assertIn("net_adjustment", r.json())

    # -- pagination ---------------------------------------------------------------

    def test_list_pagination(self):
        for _ in range(3):
            self.closed_shift()
        r = self.call("admin", "GET", "/api/shifts?limit=2")
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        self.assertEqual(len(rows), 2)
        opened = [x["opened_at"] for x in rows]
        self.assertEqual(opened, sorted(opened, reverse=True), "newest shift first")
        r = self.call("admin", "GET", "/api/shifts")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertLessEqual(len(r.json()), 30, "the default page is 30")
        # the list hides the drawer figures from non-privileged roles but stays readable
        r = self.call("cashier", "GET", "/api/shifts?limit=1")
        self.assertEqual(r.status_code, 200, r.text)

    # -- idempotency --------------------------------------------------------------

    def test_cash_out_idempotency_key_replays(self):
        shift_id = self.open_shift()
        body = {"description": "idempotent water bill", "amount": 42.5, "reference_no": "R-1"}
        key = "contract-test-cashout-1"
        r1 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out", body,
                       headers={"Idempotency-Key": key})
        self.assertEqual(r1.status_code, 200, r1.text)
        r2 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out", body,
                       headers={"Idempotency-Key": key})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        db = SessionLocal()
        try:
            rows = db.query(Expense).filter(Expense.description == "idempotent water bill").all()
            self.assertEqual(len(rows), 1, "the replay must not record the payment twice")
        finally:
            db.close()
        # the same key with a different body is a client bug
        r3 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out",
                       {"description": "idempotent water bill", "amount": 43},
                       headers={"Idempotency-Key": key})
        self.assert_envelope(r3, 422, "idempotency_key_reused")
        # a malformed key is refused before anything runs
        r4 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out", body,
                       headers={"Idempotency-Key": "x" * 121})
        self.assert_envelope(r4, 422, "idempotency_key_invalid")
        self.close_ok(shift_id)

    def test_cash_out_double_submit_without_a_key_is_deduped(self):
        shift_id = self.open_shift()
        body = {"description": "double clicked gas bill", "amount": 60, "reference_no": "G-9"}
        r1 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out", body)
        r2 = self.call("admin", "POST", f"/api/shifts/{shift_id}/cash-out", body)
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.close_ok(shift_id)

    # -- daily closing --------------------------------------------------------------

    def test_daily_closing_contract(self):
        r = self.call("admin", "GET", "/api/finance/daily-closing")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        for key in ("day", "sales", "returns", "expenses", "shifts", "reconciliation"):
            self.assertIn(key, body)
        r = self.call("admin", "GET", "/api/finance/daily-closing?branch_id=424242")
        self.assert_envelope(r, 400, "branch_invalid")
        r = self.call("admin", "GET", "/api/finance/daily-closing/export?fmt=pdf")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/pdf")


if __name__ == "__main__":
    unittest.main()
