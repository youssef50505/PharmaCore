"""The same four questions, on the two routes the cashier actually uses: /api/sales and /api/returns."""
import os, sys, tempfile, threading, unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pos_idem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'p.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from app.core import clock
from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import Branch, IdempotencyKey, Medicine, MedicineBatch, Sale, SaleReturn
from app.modules.platform.seed import seed_database

IN_PROGRESS = "idempotency_request_in_progress"
OUTCOME_UNKNOWN = "idempotency_outcome_unknown"
REUSED = "idempotency_key_reused"

class PosIdemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine); Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            b = db.query(Branch.id).order_by(Branch.id).first()[0]
            cls.branch_id = b
            med = db.query(Medicine).first()
            cls.medicine_id = med.id
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id,
                                                   MedicineBatch.quantity > 0).first()
            if batch is None:
                batch = MedicineBatch(medicine_id=med.id, branch_id=b, batch_number="POS-B1", quantity=500,
                                      loose_units=0, initial_quantity=500,
                                      purchase_price=float(med.purchase_price or 1),
                                      expiry_date=clock.today() + timedelta(days=400), status="active")
                db.add(batch)
            batch.branch_id = b; batch.quantity = max(batch.quantity or 0, 500)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        tok = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": "Bearer " + tok}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 500})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def post(self, path, body, key=None):
        h = dict(self.h)
        if key: h["Idempotency-Key"] = key
        r = self.c.post(path, headers=h, json=body)
        try: return r.status_code, r.json()
        except Exception: return r.status_code, {"detail": r.text}

    def sale(self, key=None, qty=1):
        return self.post("/api/sales", {"branch_id": self.branch_id,
                                        "items": [{"medicine_id": self.medicine_id, "quantity": qty}],
                                        "payment_method": "cash", "amount_paid": 100000}, key)

    def ret(self, key=None, qty=1):
        return self.post("/api/returns", {"branch_id": self.branch_id, "refund_method": "cash",
                                          "items": [{"medicine_id": self.medicine_id, "quantity": qty}]}, key)

    def count(self, model):
        db = SessionLocal()
        try: return db.query(model).count()
        finally: db.close()

    def routes(self):
        return [("sales", self.sale, Sale), ("returns", self.ret, SaleReturn)]

    def age(self, key, minutes):
        db = SessionLocal()
        try:
            row = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
            if row is None: return False
            row.status_code = None; row.created_at = clock.now() - timedelta(minutes=minutes)
            db.commit(); return True
        finally: db.close()

    def pair(self, call):
        out = []; bar = threading.Barrier(2)
        def fire():
            bar.wait(); out.append(call())
        ts = [threading.Thread(target=fire) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        return out

    def test_z0_probe(self):
        st, body = self.sale()
        print("SALE", st, body, flush=True)
        st2, body2 = self.ret()
        print("RET ", st2, body2, flush=True)

    def test_a_keyless_pair(self):
        """No key: the middleware must not invent one. Two tills pressing at once are two requests, and the
        business rules decide - never a 409 from the middleware."""
        for name, call, model in self.routes():
            with self.subTest(route=name):
                before = self.count(model)
                out = self.pair(call)
                codes = [s for s, _ in out]
                self.assertNotIn(409, codes, f"{name}: the middleware refused a submit with no key: {out}")
                self.assertNotIn(499, codes, f"{name}: nothing is unknown without a key: {out}")
                self.assertEqual(self.count(model) - before, codes.count(200),
                                 f"{name}: every accepted submit is one document: {out}")

    def test_a2_keyless_in_a_row(self):
        """Sequential identical requests are two real sales - this must stay two.

        Two customers behind each other with the same cart is a real sale, not a duplicate. If anyone ever
        changes this expectation to one document, the till has stopped selling."""
        for name, call, model in self.routes():
            with self.subTest(route=name):
                before = self.count(model)
                self.assertEqual(call()[0], 200)
                self.assertEqual(call()[0], 200)
                self.assertEqual(self.count(model) - before, 2, f"{name}: two documents")

    def test_b_dead_key(self):
        for name, call, model in self.routes():
            with self.subTest(route=name):
                key = f"pos-dead-{name}"
                self.assertEqual(call(key)[0], 200)
                before = self.count(model)
                self.assertTrue(self.age(key, 6), f"{name}: no middleware row")
                status, body = call(key)
                self.assertEqual(status, 499, body)
                self.assertEqual(body.get("code"), OUTCOME_UNKNOWN, body)
                self.assertEqual(self.count(model), before, f"{name}: a dead attempt must not re-run")
                self.assertIn("retry_path", body); self.assertIn("retry_at", body)

    def test_c_dead_key_other_body(self):
        for name, call, model in self.routes():
            with self.subTest(route=name):
                key = f"pos-diff-{name}"
                self.assertEqual(call(key)[0], 200)
                before = self.count(model)
                self.assertTrue(self.age(key, 6))
                status, body = call(key, 9)
                self.assertEqual(status, 422, body)
                self.assertEqual(body.get("code"), REUSED, body)
                self.assertEqual(self.count(model), before, f"{name}: nothing written")

    def test_d_running_key(self):
        for name, call, model in self.routes():
            with self.subTest(route=name):
                key = f"pos-busy-{name}"
                self.assertEqual(call(key)[0], 200)
                before = self.count(model)
                self.assertTrue(self.age(key, 0))
                status, body = call(key)
                self.assertEqual(status, 409, body)
                self.assertEqual(body.get("code"), IN_PROGRESS, body)
                self.assertEqual(self.count(model), before, f"{name}: nothing written")

if __name__ == "__main__":
    unittest.main()
