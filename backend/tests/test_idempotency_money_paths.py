"""The Idempotency-Key header covers every POST that moves money, stock or the document behind it.

Measured on ec5e7860: `POST /api/customers/{id}/payments` was not in the middleware's path list, so the standard
`Idempotency-Key` header was ignored there and a double submit recorded two payments. The only protection was a key
inside the request body, and a body key is not the contract: a client that follows the header standard got nothing.

Three things are held down here: the list covers the money routes and only them, two simultaneous requests with one
key leave one document, and a request that died while running does not lock its key forever.
"""
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_idem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'idem.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.idempotency import PATHS, STALE_RUNNING  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, CustomerPayment, IdempotencyKey  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class IdempotencyPathCoverage(unittest.TestCase):
    """The list itself: money POSTs are in it, everything else is out."""

    COVERED = [
        "/api/suppliers/payments", "/api/suppliers/4/returns",
        "/api/purchases", "/api/purchases/9/receive", "/api/purchases/9/approve", "/api/purchases/9/cancel",
        "/api/customers/7/payments", "/api/customers/7/write-off",
        "/api/sales", "/api/sales/12/refund", "/api/sales/12/returns", "/api/sales/12/delivery/remit",
        "/api/returns", "/api/return-approval-requests/3/approve", "/api/return-approval-requests/3/reject",
        "/api/inventory/adjust", "/api/inventory/stocktake", "/api/inventory/counts/2/approve",
        "/api/branches/transfers", "/api/transfers/ship", "/api/transfers/5/receive", "/api/expirations/8/action",
        "/api/medicines/batches",
        "/api/shifts/open", "/api/shifts/3/close", "/api/shifts/3/reopen", "/api/shifts/3/corrections",
        "/api/shifts/3/handover", "/api/shifts/3/cash-out",
        "/api/cash-out-requests/6/approve", "/api/cash-out-requests/6/reject",
        "/api/ledger/opening-balances", "/api/ledger/opening-balances/parties",
        "/api/ledger/opening-balances/parties/correct", "/api/ledger/statutory-dues/settlements",
        "/api/advances", "/api/advances/settle", "/api/advances/2/cancel", "/api/advances/2/skip",
        "/api/payroll/run", "/api/finance/expenses",
        "/api/insurance/companies/3/settlements",
    ]

    def test_every_money_post_is_covered(self):
        missing = [path for path in self.COVERED if not PATHS.match(path)]
        self.assertEqual(missing, [], f"these money POSTs ignore the Idempotency-Key header: {missing}")

    def test_routes_that_move_nothing_stay_out(self):
        # a list that matches everything protects nothing: it would store an answer for a login and hold a key on a
        # read. The documents here carry no figure.
        for path in ["/api/auth/login", "/api/held-invoices", "/api/suppliers", "/api/medicines",
                     "/api/customers", "/api/purchases/9/../receive", "/api/sales/12"]:
            self.assertFalse(PATHS.match(path), f"{path} does not create money, stock or a money document")


class IdempotencyUnderConcurrency(unittest.TestCase):
    """Two requests, one key, one document - measured with threads and a barrier, not with a sleep."""

    # A customer's phone is unique on file, so every customer this class builds needs a number no earlier row holds.
    _phones = 0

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
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200

    def a_customer_owing(self, amount=100.0):
        # A counter, not the clock: `clock.now().microsecond % 10000` repeats every 10 ms and a customer create takes
        # about that long, so two rounds of the loop below minted the same number and the second create was refused
        # with customer_phone_shared before either payment was sent (#2532).
        IdempotencyUnderConcurrency._phones += 1
        r = self.c.post("/api/customers", headers=self.h,
                        json={"name_en": "Idem Cust",
                              "phone": f"0100000{IdempotencyUnderConcurrency._phones:04d}",
                              "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["id"]
        db = SessionLocal()
        try:
            row = db.get(Customer, cid)
            row.debt_balance = amount
            db.commit()
        finally:
            db.close()
        return cid

    def payments_of(self, customer_id):
        """Rows on the business table. The header key lives in the middleware's own table, not on the payment row -
        that difference is the point of the audit beside this test."""
        db = SessionLocal()
        try:
            return db.query(CustomerPayment).filter(CustomerPayment.customer_id == customer_id).count()
        finally:
            db.close()

    def test_two_simultaneous_payments_with_one_key_record_one_payment(self):
        body = {"amount": 10.0, "method": "cash", "branch_id": 1, "note": ""}
        for attempt in range(10):
            cid = self.a_customer_owing()  # a fresh debt each round, so the count is this round's payments
            key = f"race-{attempt}-{clock.now().microsecond}"
            barrier = threading.Barrier(2)

            def pay():
                barrier.wait(timeout=10)  # both requests are inside the server before either is answered
                return self.c.post(f"/api/customers/{cid}/payments", headers={**self.h, "Idempotency-Key": key},
                                   json=body)

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = [f.result() for f in (pool.submit(pay), pool.submit(pay))]
            codes = sorted(r.status_code for r in responses)
            self.assertEqual(self.payments_of(cid), 1,
                             f"attempt {attempt}: {codes} recorded {self.payments_of(cid)} payments")
            self.assertIn(codes, ([200, 200], [200, 409]), f"attempt {attempt}: unexpected answers {codes}")
            if codes == [200, 200]:  # the second one replayed the stored answer instead of paying again
                self.assertTrue(any(r.headers.get("Idempotent-Replayed") == "true" for r in responses), codes)

    def test_a_running_request_answers_409_and_a_dead_one_answers_499_without_running(self):
        """Two different states, two different answers: 409 while the first is alive, 499 once it is dead.

        A dead request may already have written its document, so re-running it is how a shipment or a payment lands
        twice. The key becomes a tombstone that says "we do not know", and nothing is executed."""
        cid = self.a_customer_owing()
        key = f"pending-{clock.now().microsecond}"
        body = {"amount": 5.0, "method": "cash", "branch_id": 1, "note": ""}
        path = f"/api/customers/{cid}/payments"
        db = SessionLocal()
        try:
            import hashlib

            import httpx
            sent = httpx.Request("POST", "http://testserver" + path, json=body).content
            db.add(IdempotencyKey(user_id=1, key=key, path=path,
                                  body_hash=hashlib.sha256(sent).hexdigest(),
                                  expires_at=clock.now() + timedelta(hours=1)))
            db.commit()
        finally:
            db.close()
        busy = self.c.post(path, headers={**self.h, "Idempotency-Key": key}, json=body)
        self.assertEqual(busy.status_code, 409, busy.text)
        self.assertEqual(busy.json()["code"], "idempotency_request_in_progress")
        self.assertEqual(self.payments_of(cid), 0)  # nothing was recorded while the first one runs

        db = SessionLocal()
        try:
            row = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).one()
            row.created_at = clock.now() - STALE_RUNNING - timedelta(minutes=1)  # the first request died
            db.commit()
        finally:
            db.close()

        unknown = self.c.post(path, headers={**self.h, "Idempotency-Key": key}, json=body)
        self.assertEqual(unknown.status_code, 499, unknown.text)
        self.assertEqual(unknown.json()["code"], "idempotency_outcome_unknown")
        self.assertTrue(unknown.json().get("detail_ar"))
        self.assertEqual(unknown.json().get("retry_path"), path)  # where to look
        self.assertTrue(unknown.json().get("retry_at"))  # and when it started
        self.assertEqual(self.payments_of(cid), 0)  # the write was NOT re-run

        again = self.c.post(path, headers={**self.h, "Idempotency-Key": key}, json=body)
        self.assertEqual(again.status_code, 499, again.text)  # the key stays closed, not freed
        self.assertEqual(self.payments_of(cid), 0)



    def test_a_dead_key_with_a_different_body_is_a_reuse_not_an_unknown(self):
        """The key names one request. A different amount under the same key is a different request, so it is refused
        as reused - not answered "we do not know", and never executed."""
        cid = self.a_customer_owing()
        key = f"reuse-{clock.now().microsecond}"
        body = {"amount": 5.0, "method": "cash", "branch_id": 1, "note": ""}
        path = f"/api/customers/{cid}/payments"
        db = SessionLocal()
        try:
            import hashlib

            import httpx
            sent = httpx.Request("POST", "http://testserver" + path, json=body).content
            db.add(IdempotencyKey(user_id=1, key=key, path=path,
                                  body_hash=hashlib.sha256(sent).hexdigest(),
                                  expires_at=clock.now() + timedelta(hours=1)))
            db.commit()
        finally:
            db.close()
        db = SessionLocal()
        try:
            row = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).one()
            row.created_at = clock.now() - STALE_RUNNING - timedelta(minutes=1)
            db.commit()
        finally:
            db.close()
        other = self.c.post(path, headers={**self.h, "Idempotency-Key": key}, json={**body, "amount": 50.0})
        self.assertEqual(other.status_code, 422, other.text)
        self.assertEqual(other.json()["code"], "idempotency_key_reused")
        self.assertEqual(self.payments_of(cid), 0)  # nothing was executed with the new amount either

if __name__ == "__main__":
    unittest.main()
