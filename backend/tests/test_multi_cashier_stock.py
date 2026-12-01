"""Ten cashiers sell the last 5 boxes of one batch at the same moment (a pharmacy LAN with several tills).

Exactly 5 sales go through, the other 5 are refused with a clear 400, stock ends at 0 and never below, and
nothing answers 500. On PostgreSQL the same test runs with the per-process lock off, standing in for other workers."""
import contextlib
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tills_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tills.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

START_STOCK = 5
CASHIERS = 10


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class MultiCashierTests(unittest.TestCase):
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
            batch = MedicineBatch(medicine_id=med.id, branch_id=branch, batch_number="TILLS", expiry_date=clock.today() + timedelta(days=400),
                                  quantity=START_STOCK, status="active")
            db.add(batch)
            db.commit()
            cls.branch, cls.med_id, cls.batch_id = branch, med.id, batch.id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, who):
        return self.c.post("/api/sales", headers=self.heads[who % 2], json={
            "branch_id": self.branch, "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 1000000})

    def test_last_boxes_are_not_oversold(self):
        results, gate = [], threading.Barrier(CASHIERS)

        def till(i):
            gate.wait()
            results.append(self.sell(i))

        lock_patch = mock.patch("app.core.concurrency.WRITE_LOCK", contextlib.nullcontext()) if engine.dialect.name == "postgresql" else contextlib.nullcontext()
        with lock_patch:
            ts = [threading.Thread(target=till, args=(i,)) for i in range(CASHIERS)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        codes = sorted(r.status_code for r in results)
        self.assertNotIn(500, codes, [r.text[:200] for r in results if r.status_code == 500])
        self.assertEqual(codes.count(200), START_STOCK, codes)
        self.assertTrue(all(c in (200, 400, 409) for c in codes), codes)
        with SessionLocal() as db:
            left = db.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).first().quantity
        self.assertEqual(left, 0)


if __name__ == "__main__":
    unittest.main()
