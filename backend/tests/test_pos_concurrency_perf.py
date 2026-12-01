"""POS sale creation under concurrent cashiers: stock stays exact, invoice numbers stay unique, latency stays sane,
and GET /api/sales keeps a flat query count for sales created through the API. Isolated DB.

On PostgreSQL the per-process write lock is switched off, standing in for other workers."""
import contextlib
import os
import statistics
import sys
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posconc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posconc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

CASHIERS = 8
SALES_EACH = 3
START_STOCK = 500
# Generous ceiling for a shared CI box: it only catches a sale that hangs or serialises badly, not normal jitter.
P95_LIMIT_S = 15.0


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _lock_patch():
    if engine.dialect.name == "postgresql":
        return mock.patch("app.core.concurrency.WRITE_LOCK", contextlib.nullcontext())
    return contextlib.nullcontext()


class PosConcurrencyPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.heads = [login(cls.c, "admin", "admin123"), login(cls.c, "cashier", "cash123")]
        with SessionLocal() as db:
            branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            admin = db.query(User).filter(User.username == "admin").first().id
            if not db.query(Shift).filter(Shift.branch_id == branch, Shift.status == "open").first():
                db.add(Shift(branch_id=branch, opened_by=admin, opening_cash=0, status="open"))
            med = db.query(Medicine).filter(Medicine.is_active == True).first()  # noqa: E712
            for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch).all():
                b.quantity = 0
                b.loose_units = 0
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=branch, batch_number="CONC", expiry_date=clock.today() + timedelta(days=400),
                                  quantity=START_STOCK, status="active")
            db.add(batch)
            db.commit()
            cls.branch, cls.med_id, cls.batch_id = branch, med.id, batch.id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, who, qty=1):
        t0 = time.perf_counter()
        r = self.c.post("/api/sales", headers=self.heads[who % 2], json={
            "branch_id": self.branch, "items": [{"medicine_id": self.med_id, "quantity": qty, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 1000000})
        return r, time.perf_counter() - t0

    def test_TC_POS_CONC_01_stock_is_exact_and_invoices_unique(self):
        with SessionLocal() as db:
            before = db.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).first().quantity
            sales_before = db.query(Sale).count()
        results, gate = [], threading.Barrier(CASHIERS)

        def till(i):
            gate.wait()
            for k in range(SALES_EACH):
                results.append(self.sell(i, qty=1 + (i + k) % 3))

        with _lock_patch():
            ts = [threading.Thread(target=till, args=(i,)) for i in range(CASHIERS)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        total = CASHIERS * SALES_EACH
        self.assertEqual(len(results), total)
        codes = [r.status_code for r, _ in results]
        self.assertEqual(codes, [200] * total, [r.text[:200] for r, _ in results if r.status_code != 200])
        sold = sum(1 + (i + k) % 3 for i in range(CASHIERS) for k in range(SALES_EACH))
        with SessionLocal() as db:
            left = db.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).first().quantity
            sales_after = db.query(Sale).count()
        self.assertEqual(before - left, sold, "stock decrement lost or doubled an update")
        self.assertEqual(sales_after - sales_before, total)
        invoices = [r.json()["invoice_number"] for r, _ in results]
        self.assertEqual(len(set(invoices)), total, "duplicate invoice numbers under concurrency")

    def test_TC_POS_CONC_02_latency_stays_bounded(self):
        lat, gate = [], threading.Barrier(CASHIERS)

        def till(i):
            gate.wait()
            for _ in range(SALES_EACH):
                r, dt = self.sell(i)
                self.assertEqual(r.status_code, 200, r.text[:200])
                lat.append(dt)

        with _lock_patch():
            ts = [threading.Thread(target=till, args=(i,)) for i in range(CASHIERS)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual(len(lat), CASHIERS * SALES_EACH)
        lat.sort()
        p95 = lat[max(0, int(len(lat) * 0.95) - 1)]
        print(f"\nPOS concurrent sale latency: n={len(lat)} median={statistics.median(lat) * 1000:.0f}ms p95={p95 * 1000:.0f}ms max={lat[-1] * 1000:.0f}ms")
        self.assertLess(p95, P95_LIMIT_S)

    def test_TC_POS_CONC_03_history_query_count_is_flat_for_api_sales(self):
        for i in range(6):
            r, _ = self.sell(i)
            self.assertEqual(r.status_code, 200, r.text[:200])

        def count(path):
            n = {"v": 0}

            def cnt(*a, **k):
                n["v"] += 1
            event.listen(engine, "before_cursor_execute", cnt)
            try:
                r = self.c.get(path, headers=self.heads[0])
            finally:
                event.remove(engine, "before_cursor_execute", cnt)
            return r, n["v"]

        r1, c1 = count("/api/sales?limit=2")
        r2, c2 = count("/api/sales?limit=6")
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual((len(r1.json()), len(r2.json())), (2, 6))
        self.assertEqual(c1, c2, f"GET /api/sales queries grew with the page: {c1} vs {c2}")


if __name__ == "__main__":
    unittest.main()
