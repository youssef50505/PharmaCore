"""Four money-moving POSTs, the same four questions about a repeated submit.

Every path that moves money or stock has to answer the same way when a client retries:

  * no key, two at once        -> one document (a retried submit is not a second order)
  * key, retry after the dead-row window -> `idempotency_outcome_unknown`, nothing runs, nothing moves
  * key, retry with a different body after that window -> 422 `idempotency_key_reused`
  * key, first attempt still running -> 409 `idempotency_request_in_progress`, nothing runs

Measured on main (ec5e7860) before the change, per route, the answers are not the same - this file records where.
Each route carries a marker in its own free-text field (`reference_no`, `notes`, `reason`) so the count is only of
this test's documents and never of the seed's.

The routes: `POST /api/suppliers/payments`, `POST /api/purchases`, `POST /api/transfers/ship`,
`POST /api/inventory/adjust`.
"""
import os
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paths_idem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'i.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, IdempotencyKey, Medicine, MedicineBatch, PurchaseOrder, StockMovement,  # noqa: E402
                        StockTransfer, Supplier, SupplierPayment)
from app.modules.platform.seed import seed_database  # noqa: E402

MARK = "IDEM-CHECK"
IN_PROGRESS = "idempotency_request_in_progress"
OUTCOME_UNKNOWN = "idempotency_outcome_unknown"
REUSED = "idempotency_key_reused"


class MoneyPathIdempotencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            supplier = db.query(Supplier).first()
            supplier.balance_due = 1_000_000.0
            cls.supplier_id = supplier.id
            branches = db.query(Branch.id).order_by(Branch.id).limit(2).all()
            cls.branch_id = branches[0][0]
            cls.other_branch_id = branches[1][0] if len(branches) > 1 else branches[0][0]
            med = db.query(Medicine).first()
            cls.medicine_id = med.id
            # stock in the sending branch, so a transfer has something to ship
            batch = (db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id,
                                                    MedicineBatch.quantity > 0).first())
            if batch is None:
                batch = MedicineBatch(medicine_id=med.id, branch_id=cls.branch_id, batch_number="IDEM-B1",
                                      quantity=500, loose_units=0, initial_quantity=500,
                                      purchase_price=float(med.purchase_price or 1),
                                      expiry_date=clock.today() + timedelta(days=400), status="active")
                db.add(batch)
            batch.branch_id = cls.branch_id
            batch.quantity = max(batch.quantity or 0, 500)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": "Bearer " + token}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- the four routes: (name, post(key, amount_override), count()) -------------------------------------------
    def _post(self, path, body, key=None):
        headers = dict(self.h)
        if key:
            headers["Idempotency-Key"] = key
        r = self.c.post(path, headers=headers, json=body)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001 - a non-json error body is still an answer to report
            payload = {"detail": r.text}
        return r.status_code, payload

    def pay(self, key=None, amount=100.0):
        return self._post("/api/suppliers/payments",
                          {"supplier_id": self.supplier_id, "amount": amount, "payment_method": "bank_transfer",
                           "reference_no": MARK}, key)

    def purchase(self, key=None, quantity=5):
        return self._post("/api/purchases",
                          {"supplier_id": self.supplier_id, "branch_id": self.branch_id,
                           "notes": MARK, "items": [{"medicine_id": self.medicine_id,
                                                     "quantity_ordered": quantity, "unit_cost": 10.0}]}, key)

    def ship(self, key=None, quantity=1):
        return self._post("/api/transfers/ship",
                          {"from_branch_id": self.branch_id, "to_branch_id": self.other_branch_id,
                           "medicine_id": self.medicine_id, "quantity": quantity, "notes": MARK}, key)

    def adjust(self, key=None, quantity=1):
        return self._post("/api/inventory/adjust",
                          {"medicine_id": self.medicine_id, "branch_id": self.branch_id,
                           "movement_type": "adjustment_in", "quantity": quantity, "reason": MARK}, key)

    def routes(self):
        return [("suppliers/payments", self.pay, self._count_payments),
                ("purchases", self.purchase, self._count_purchases),
                ("transfers/ship", self.ship, self._count_transfers),
                ("inventory/adjust", self.adjust, self._count_movements)]

    def _count_payments(self):
        db = SessionLocal()
        try:
            return db.query(SupplierPayment).filter(SupplierPayment.reference_no == MARK).count()
        finally:
            db.close()

    def _count_purchases(self):
        db = SessionLocal()
        try:
            return db.query(PurchaseOrder).filter(PurchaseOrder.notes == MARK).count()
        finally:
            db.close()

    def _count_transfers(self):
        db = SessionLocal()
        try:
            return db.query(StockTransfer).filter(StockTransfer.notes == MARK).count()
        finally:
            db.close()

    def _count_movements(self):
        db = SessionLocal()
        try:
            return db.query(StockMovement).filter(StockMovement.reason == MARK).count()
        finally:
            db.close()

    # --- helpers -----------------------------------------------------------------------------------------------
    def age_the_row(self, key, minutes):
        """The first attempt as the middleware records a dead one: no answer, this old."""
        db = SessionLocal()
        try:
            row = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
            if row is None:
                return False
            row.status_code = None
            row.created_at = clock.now() - timedelta(minutes=minutes)
            db.commit()
            return True
        finally:
            db.close()

    def pair(self, call):
        out = []
        barrier = threading.Barrier(2)

        def fire():
            barrier.wait()
            out.append(call())

        threads = [threading.Thread(target=fire) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return out

    # --- the four questions ------------------------------------------------------------------------------------
    def test_a_two_keyless_submits_at_once_are_never_refused_by_the_middleware(self):
        """Two submits with no key are two requests the server cannot tell apart from one resend.

        So it must not invent a key from the body. The second of two real customers has to get through and the
        business rules - the last box on the shelf, the debt already settled - decide the outcome. A 409 from the
        middleware here refuses a real sale: six buyers on three boxes came back as five refusals and one sale."""
        for name, call, count in self.routes():
            with self.subTest(route=name):
                before = count()
                out = self.pair(call)
                codes = [status for status, _ in out]
                self.assertNotIn(409, codes, f"{name}: the middleware refused a submit that carried no key: {out}")
                self.assertNotIn(499, codes, f"{name}: nothing can be an unknown outcome without a key: {out}")
                self.assertEqual(count() - before, codes.count(200),
                                 f"{name}: every accepted submit is one document and nothing else writes: {out}")

    def test_a2_two_keyless_submits_in_a_row_are_both_allowed(self):
        """The same order typed twice, seconds apart, is a real second order. The guard must not stop it."""
        for name, call, count in self.routes():
            with self.subTest(route=name):
                before = count()
                self.assertEqual(call()[0], 200)
                self.assertEqual(call()[0], 200)
                self.assertEqual(count() - before, 2,
                                 f"{name}: two separate submits seconds apart are two documents, not one")

    def test_b_a_retry_after_the_dead_row_window_moves_nothing(self):
        for name, call, count in self.routes():
            with self.subTest(route=name):
                key = f"dead-{name}"
                self.assertEqual(call(key)[0], 200)
                before = count()
                self.assertTrue(self.age_the_row(key, 6),
                                f"{name}: the path is not in PATHS - the middleware wrote no row for {key}")
                status, body = call(key)
                self.assertEqual(status, 499, body)
                self.assertEqual(body.get("code"), OUTCOME_UNKNOWN, body)
                self.assertEqual(count(), before, f"{name}: a dead first attempt must not be re-run")
                # the row itself has to end at 499, and the answer has to tell the client where to look and until when
                db = SessionLocal()
                try:
                    row = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
                    self.assertEqual(row.status_code, 499, f"{name}: the dead row has to be marked 499, not left open")
                finally:
                    db.close()
                self.assertIn("retry_path", body, body)
                self.assertIn("retry_at", body, body)

    def test_c_a_dead_retry_with_a_different_body_is_refused(self):
        for name, call, count in self.routes():
            with self.subTest(route=name):
                key = f"dead-diff-{name}"
                self.assertEqual(call(key)[0], 200)
                before = count()
                self.assertTrue(self.age_the_row(key, 6), f"{name}: no middleware row for {key}")
                status, body = call(key, 250 if name == "suppliers/payments" else 9)
                self.assertIn(status, (409, 422), body)
                self.assertNotEqual(status, 200, f"{name}: a different body under the same key is not a new document")
                if status == 422:
                    self.assertEqual(body.get("code"), REUSED, body)
                self.assertEqual(count(), before, f"{name}: nothing may be written")

    def test_d_a_retry_while_the_first_is_running_is_409(self):
        for name, call, count in self.routes():
            with self.subTest(route=name):
                key = f"busy-{name}"
                self.assertEqual(call(key)[0], 200)
                before = count()
                self.assertTrue(self.age_the_row(key, 0), f"{name}: no middleware row for {key}")
                status, body = call(key)
                self.assertEqual(status, 409, body)
                self.assertEqual(body.get("code"), IN_PROGRESS, body)
                self.assertEqual(count(), before, f"{name}: a running first attempt moves nothing")


if __name__ == "__main__":
    unittest.main()
