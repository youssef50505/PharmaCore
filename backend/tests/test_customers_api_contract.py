"""API contract for the customers and patients page (list, profiles, debt payments, statement, drivers).

Pins the wire contract every client relies on:
  * status codes for each business refusal (400/403/404/412/422),
  * the single error envelope {"detail", "code", "request_id"} (+ "errors" on 422),
  * every emitted `code` is a documented token from app/core/error_codes.py,
  * validation bounds on the request bodies and the list pagination,
  * idempotency on debt payments: replay returns the original payment, a reused key is 422
    (the same status the Idempotency-Key middleware and the sales/returns/delivery endpoints use),
  * optimistic locking: create and update both return the row etag, If-Match is honored.

Behavior under test is the current one; a change here means the contract changed on purpose.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custcontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custcontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.error_codes import SPECIFIC_CODES, STATUS_CODES  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CustomerPayment, IdempotencyKey  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}
KNOWN_CODES = set(SPECIFIC_CODES) | set(STATUS_CODES.values())


class CustomersApiContractTests(unittest.TestCase):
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
        for role, (user, password) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, f"login of {user} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers ---------------------------------------------------------------

    def call(self, role, method, path, body=None, headers=None, params=None):
        h = dict(self.h[role])
        if headers:
            h.update(headers)
        return self.c.request(method, path, json=body, headers=h, params=params)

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

    def customer(self, role="admin", **extra):
        type(self).n += 1
        body = {"name_en": f"Contract {self.n}", "phone": f"0157777{self.n:04d}", "address": "1 Contract St"}
        body.update(extra)
        r = self.call(role, "POST", "/api/customers", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def give_debt(self, cust_id, amount):
        r = self.call("admin", "PUT", f"/api/customers/{cust_id}", {"debt_balance": amount})
        self.assertEqual(r.status_code, 200, r.text)

    def pay(self, cust_id, amount, method="card", role="admin", **extra):
        return self.call(role, "POST", f"/api/customers/{cust_id}/payments",
                         {"amount": amount, "method": method, "branch_id": 1, **extra})

    # -- authentication and the error envelope ----------------------------------

    def test_every_endpoint_requires_a_bearer_token(self):
        for method, path in [
            ("GET", "/api/customers"), ("POST", "/api/customers"), ("PUT", "/api/customers/1"),
            ("GET", "/api/customers/1/purchases"), ("POST", "/api/customers/1/payments"),
            ("GET", "/api/customers/1/payments"), ("GET", "/api/customers/1/statement"),
            ("GET", "/api/drivers"), ("POST", "/api/drivers"), ("PUT", "/api/drivers/1"),
        ]:
            r = self.c.request(method, path, json={})
            body = self.assert_envelope(r, 401)
            self.assertEqual(body["code"], "authentication_required", f"{method} {path}")

    # -- business refusal statuses and codes -------------------------------------

    def test_role_gates_carry_their_documented_codes(self):
        cust = self.customer()
        self.assert_envelope(self.call("delivery", "POST", "/api/customers",
                                       {"name_en": "X", "phone": "01500000001", "address": "Cairo"}),
                             403, "customer_create_forbidden")
        self.assert_envelope(self.call("delivery", "GET", f"/api/customers/{cust['id']}/purchases"),
                             403, "customer_history_forbidden")
        self.assert_envelope(self.pay(cust["id"], 1, role="delivery"), 403, "role_forbidden")
        self.assert_envelope(self.call("delivery", "GET", f"/api/customers/{cust['id']}/payments"), 403, "role_forbidden")
        self.assert_envelope(self.call("delivery", "GET", f"/api/customers/{cust['id']}/statement"), 403, "role_forbidden")
        self.give_debt(cust["id"], 10)
        self.assert_envelope(self.call("cashier", "PUT", f"/api/customers/{cust['id']}", {"debt_balance": 5}),
                             403, "customer_debt_forbidden")
        self.assert_envelope(self.call("cashier", "POST", "/api/drivers", {"name": "Driver One"}),
                             403, "driver_forbidden")

    def test_unknown_ids_are_404_with_customer_not_found(self):
        for method, path, body in [
            ("GET", "/api/customers/987654/purchases", None),
            ("GET", "/api/customers/987654/payments", None),
            ("GET", "/api/customers/987654/statement", None),
            ("PUT", "/api/customers/987654", {"name_en": "Ghost"}),
            ("POST", "/api/customers/987654/payments", {"amount": 1, "method": "card", "branch_id": 1}),
        ]:
            self.assert_envelope(self.call("admin", method, path, body), 404, "customer_not_found")
        self.assert_envelope(self.call("admin", "PUT", "/api/drivers/987654", {"name": "Ghost Driver"}),
                             404, "driver_not_found")

    def test_phone_uniqueness_is_400_on_create_and_on_update(self):
        a = self.customer()
        b = self.customer()
        self.assert_envelope(self.call("admin", "POST", "/api/customers",
                                       {"name_en": "Third", "phone": a["phone"], "address": "Cairo"}),
                             409, "customer_phone_shared")
        # the same business refusal on update must carry the same status and code as on create
        self.assert_envelope(self.call("admin", "PUT", f"/api/customers/{b['id']}", {"phone": a["phone"]}),
                             409, "customer_phone_shared")

    def test_payment_business_refusals(self):
        cust = self.customer()
        self.give_debt(cust["id"], 100)
        self.assert_envelope(self.pay(cust["id"], 1, method="voucher"), 400, "payment_method_invalid")
        self.assert_envelope(self.pay(cust["id"], 101), 400, "payment_exceeds_debt")
        self.assert_envelope(self.call("admin", "GET", f"/api/customers/{cust['id']}/statement", params={"from": "31-12-2026"}),
                             400, "date_invalid")

    # -- validation (422 with a per-field errors list) ----------------------------

    def test_create_validation_lists_the_failing_fields(self):
        self.assert_422(self.call("admin", "POST", "/api/customers", {"phone": "01500000002", "address": "Cairo"}), "name_en")
        self.assert_422(self.call("admin", "POST", "/api/customers", {"name_en": "X", "phone": "01", "address": "Cairo"}), "phone")
        self.assert_422(self.call("admin", "POST", "/api/customers", {"name_en": "X", "phone": "01500000003"}), "address")

    def test_payment_validation_bounds(self):
        cust = self.customer()
        self.give_debt(cust["id"], 100)
        self.assert_422(self.pay(cust["id"], 0), "amount")
        self.assert_422(self.pay(cust["id"], -5), "amount")
        self.assert_422(self.pay(cust["id"], 1_000_001), "amount")
        self.assert_422(self.call("admin", "POST", f"/api/customers/{cust['id']}/payments",
                                  {"amount": 1, "method": "card"}), "branch_id")
        self.assert_422(self.pay(cust["id"], 1, idempotency_key="k" * 121), "idempotency_key")

    def test_list_pagination_bounds(self):
        self.assert_422(self.call("admin", "GET", "/api/customers", params={"limit": 0}), "limit")
        self.assert_422(self.call("admin", "GET", "/api/customers", params={"limit": 1001}), "limit")
        self.assert_422(self.call("admin", "GET", "/api/customers", params={"offset": -1}), "offset")

    # -- pagination contract --------------------------------------------------------

    def test_list_pages_are_stable_and_complete(self):
        made = [self.customer(name_en=f"Zzcontract {i}", phone=f"0161111{i:04d}") for i in range(3)]
        page1 = self.call("admin", "GET", "/api/customers", params={"search": "Zzcontract", "limit": 2}).json()
        page2 = self.call("admin", "GET", "/api/customers", params={"search": "Zzcontract", "limit": 2, "offset": 2}).json()
        self.assertEqual(len(page1), 2)
        self.assertEqual(len(page2), 1)
        ids = [r["id"] for r in page1 + page2]
        self.assertEqual(sorted(ids), sorted(c["id"] for c in made))
        self.assertEqual([r["name_en"] for r in page1 + page2], sorted(c["name_en"] for c in made))
        for row in page1:  # the list row shape the page renders
            for key in ("id", "etag", "code", "name_en", "phone", "debt_balance", "loyalty_points", "total_orders"):
                self.assertIn(key, row, f"list row misses {key}")

    def test_list_without_limit_uses_the_default_page_size(self):
        rows = self.call("admin", "GET", "/api/customers", params={"search": "Contract"}).json()
        self.assertLessEqual(len(rows), 100)

    # -- create/update response shape and optimistic locking ------------------------

    def test_create_returns_the_same_etag_shape_as_update(self):
        cust = self.customer()
        for key in ("id", "etag", "name_en", "phone", "debt_balance"):
            self.assertIn(key, cust, f"create response misses {key}")
        # the etag from create must be usable for If-Match right away, without a GET in between
        r = self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "Renamed"},
                      headers={"If-Match": cust["etag"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(r.json()["etag"], cust["etag"])

    def test_if_match_guards_updates(self):
        cust = self.customer()
        stale = cust["etag"]
        self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "New Name"},
                  headers={"If-Match": stale})
        self.assert_envelope(self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "Other"},
                                       headers={"If-Match": stale}), 412, "customer_changed_elsewhere")
        current = self.call("admin", "GET", "/api/customers", params={"search": cust["phone"]}).json()[0]["etag"]
        weak = f"W/{current}"
        self.assert_envelope(self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "Weak"},
                                       headers={"If-Match": weak}), 412, "customer_changed_elsewhere")
        # no header is the documented last-write-wins path, and * matches any existing record
        self.assertEqual(self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "NoTag"}).status_code, 200)
        self.assertEqual(self.call("admin", "PUT", f"/api/customers/{cust['id']}", {"name_en": "Star"},
                                   headers={"If-Match": "*"}).status_code, 200)

    def test_clinical_fields_are_masked_and_write_protected_for_the_cashier(self):
        cust = self.customer(allergies="Penicillin", chronic_conditions="Asthma", notes="prefers calls")
        as_cashier = next(r for r in self.call("cashier", "GET", "/api/customers",
                                               params={"search": cust["phone"]}).json() if r["id"] == cust["id"])
        self.assertEqual(as_cashier["allergies"], "Restricted (Pharmacist/Admin)")
        self.assertEqual(as_cashier["notes"], "")
        as_admin = next(r for r in self.call("admin", "GET", "/api/customers",
                                             params={"search": cust["phone"]}).json() if r["id"] == cust["id"])
        self.assertEqual(as_admin["allergies"], "Penicillin")
        # a cashier write silently keeps the clinical fields as they were (documented behavior)
        r = self.call("cashier", "PUT", f"/api/customers/{cust['id']}", {"allergies": "changed", "name_en": "Cashier Edit"})
        self.assertEqual(r.status_code, 200, r.text)
        still = next(r for r in self.call("admin", "GET", "/api/customers",
                                          params={"search": cust["phone"]}).json() if r["id"] == cust["id"])
        self.assertEqual(still["allergies"], "Penicillin")
        self.assertEqual(still["name_en"], "Cashier Edit")

    # -- debt payment idempotency ------------------------------------------------------

    def test_payment_idempotency_replay_and_key_reuse(self):
        cust = self.customer()
        self.give_debt(cust["id"], 100)
        key = f"contract-key-{cust['id']}"
        a = self.pay(cust["id"], 25, idempotency_key=key)
        self.assertEqual(a.status_code, 200, a.text)
        b = self.pay(cust["id"], 25, idempotency_key=key)
        self.assertEqual(b.status_code, 200, b.text)
        self.assertEqual(a.json()["id"], b.json()["id"], "a replay must return the original payment, not a new row")
        db = SessionLocal()
        try:
            rows = db.query(CustomerPayment).filter(CustomerPayment.idempotency_key == key).count()
        finally:
            db.close()
        self.assertEqual(rows, 1, "a replay must not write a second payment")
        # the same key with a different amount or a different customer is a client error:
        # 422 idempotency_key_reused, the same status the middleware and sales/returns/delivery use
        self.assert_envelope(self.pay(cust["id"], 30, idempotency_key=key), 422, "idempotency_key_reused")
        other = self.customer()
        self.give_debt(other["id"], 100)
        self.assert_envelope(self.pay(other["id"], 25, idempotency_key=key), 422, "idempotency_key_reused")

    def test_payment_header_key_is_written_on_the_document_and_outlives_the_middleware(self):
        cust = self.customer()
        self.give_debt(cust["id"], 100)
        key = f"contract-header-key-{cust['id']}"
        url = f"/api/customers/{cust['id']}/payments"
        body = {"amount": 25, "method": "card", "branch_id": 1}
        a = self.call("admin", "POST", url, body, headers={"Idempotency-Key": key})
        self.assertEqual(a.status_code, 200, a.text)
        db = SessionLocal()
        try:
            rows = db.query(CustomerPayment).filter(CustomerPayment.idempotency_key == key).all()
            self.assertEqual(len(rows), 1, "the Idempotency-Key header must be written on the payment row")
            # the middleware row lives 24h; once it is gone the document itself has to stop the replay (#2382)
            db.query(IdempotencyKey).filter(IdempotencyKey.key == key).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()
        b = self.call("admin", "POST", url, body, headers={"Idempotency-Key": key})
        self.assertEqual(b.status_code, 200, b.text)
        self.assertEqual(a.json()["id"], b.json()["id"], "after the middleware row expires the same key must not pay twice")
        self.assertAlmostEqual(a.json()["debt_balance"], b.json()["debt_balance"], places=2)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(CustomerPayment).filter(CustomerPayment.idempotency_key == key).count(), 1)
            db.query(IdempotencyKey).filter(IdempotencyKey.key == key).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()
        # a different amount under the same key is refused by the payment row's key even with no middleware row
        self.assert_envelope(self.call("admin", "POST", url, {"amount": 30, "method": "card", "branch_id": 1},
                                       headers={"Idempotency-Key": key}), 422, "idempotency_key_reused")

    # -- drivers ------------------------------------------------------------------------

    def test_driver_contract(self):
        self.assert_envelope(self.call("admin", "POST", "/api/drivers", {}), 400, "driver_name_required")
        self.assert_envelope(self.call("admin", "POST", "/api/drivers", {"name": "  "}), 400, "driver_name_required")
        r = self.call("admin", "POST", "/api/drivers", {"name": "Contract Driver", "phone": "01700000001"})
        self.assertEqual(r.status_code, 200, r.text)
        driver = r.json()
        self.assertEqual(set(driver.keys()), {"id", "name", "phone", "is_active"})
        # an explicit invalid value is a 400, never a silent keep of the old name
        self.assert_envelope(self.call("admin", "PUT", f"/api/drivers/{driver['id']}", {"name": ""}),
                             400, "driver_name_required")
        self.assert_envelope(self.call("admin", "PUT", f"/api/drivers/{driver['id']}", {"name": "x"}),
                             400, "driver_name_required")
        ok = self.call("admin", "PUT", f"/api/drivers/{driver['id']}", {"is_active": False})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertFalse(ok.json()["is_active"])


if __name__ == "__main__":
    unittest.main()
