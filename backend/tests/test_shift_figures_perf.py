"""Shift figures (GET /api/shifts/current, owner view): the query count must not grow with the rows in the drawer.

TC-SHIFT-PERF-01: split-tender sales (payments loaded in one query, not one per sale).
TC-SHIFT-PERF-02: whole-invoice refunds (sales read in one query for the per-person view).
TC-SHIFT-PERF-03: returns on credit sales (no sale + prior-returns lookup per return).
TC-SHIFT-PERF-05: the daily closing report.
TC-SHIFT-PERF-04: the figures stay exact (cash in/out per person adds up to expected cash).
Isolated DB.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Sale, SalePayment, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ShiftFiguresPerfTests(unittest.TestCase):
    seq = 0

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        r = cls.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=cls.h)
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sale(self, db, **kw):
        type(self).seq += 1
        u = db.query(User).filter(User.username == "admin").first()
        s = Sale(invoice_number=f"SP-{self.seq:05d}", branch_id=u.branch_id, cashier_id=u.id, shift_id=self.shift_id,
                 subtotal=100, total_amount=100, amount_paid=100, status="completed",
                 created_at=clock.now(), **{"payment_method": "cash", **kw})
        db.add(s)
        db.flush()
        return s, u

    def add_split(self, n):
        with SessionLocal() as db:
            for _ in range(n):
                s, _u = self._sale(db, payment_method="split")
                db.add(SalePayment(sale_id=s.id, method="cash", amount=60))
                db.add(SalePayment(sale_id=s.id, method="card", amount=40))
            db.commit()

    def add_refunds(self, n):
        with SessionLocal() as db:
            for _ in range(n):
                s, u = self._sale(db, refund_shift_id=self.shift_id)
                s.status = "refunded"
                db.add(AuditLog(user_id=u.id, action="SALE_REFUNDED", entity_type="sale", entity_id=str(s.id), created_at=clock.now()))
            db.commit()

    def add_credit_returns(self, n):
        with SessionLocal() as db:
            for _ in range(n):
                s, u = self._sale(db, payment_method="credit")
                s.amount_paid = 30
                db.add(SaleReturn(sale_id=s.id, branch_id=s.branch_id, shift_id=self.shift_id, user_id=u.id,
                                  refund_method="credit", refund_amount=50, created_at=clock.now()))
            db.commit()

    def _count(self):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get("/api/shifts/current", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["shift"], n["v"]

    def _flat(self, adder):
        adder(2)
        _s, c1 = self._count()
        adder(20)
        _s, c2 = self._count()
        self.assertEqual(c1, c2, f"queries grew with the rows: {c1} vs {c2}")

    def test_TC_SHIFT_PERF_01_split_sales_flat(self):
        self._flat(self.add_split)

    def test_TC_SHIFT_PERF_02_refunds_flat(self):
        self._flat(self.add_refunds)

    def test_TC_SHIFT_PERF_03_credit_returns_flat(self):
        self._flat(self.add_credit_returns)

    def test_TC_SHIFT_PERF_05_daily_closing_flat(self):
        from datetime import date
        day = clock.today().isoformat()

        def closing():
            n = {"v": 0}

            def cnt(*a, **k):
                n["v"] += 1
            event.listen(engine, "before_cursor_execute", cnt)
            try:
                r = self.c.get(f"/api/finance/daily-closing?day={day}", headers=self.h)
            finally:
                event.remove(engine, "before_cursor_execute", cnt)
            self.assertEqual(r.status_code, 200, r.text)
            return n["v"]
        self.add_split(2)
        self.add_credit_returns(2)
        c1 = closing()
        self.add_split(20)
        self.add_credit_returns(20)
        self.assertEqual(c1, closing(), "daily closing queries grew with the rows")

    def test_TC_SHIFT_PERF_06_shift_list_flat(self):
        """GET /api/shifts (owner): history rows cost a fixed number of queries, not a few per shift."""
        from app.models import Register

        def listing(limit):
            n = {"v": 0}

            def cnt(*a, **k):
                n["v"] += 1
            event.listen(engine, "before_cursor_execute", cnt)
            try:
                r = self.c.get(f"/api/shifts?limit={limit}", headers=self.h)
            finally:
                event.remove(engine, "before_cursor_execute", cnt)
            self.assertEqual(r.status_code, 200, r.text)
            return n["v"], len(r.json())
        with SessionLocal() as db:
            u = db.query(User).filter(User.username == "admin").first()
            reg = db.query(Register).first().id
            for k in range(12):
                db.add(Shift(branch_id=u.branch_id, register_id=reg, opened_by=u.id, opened_at=clock.now(), closed_at=clock.now(),
                             opening_cash=0, expected_cash=0, counted_cash=0, difference=0, status="closed", closed_by=u.id))
            db.commit()
        c1, n1 = listing(2)
        c2, n2 = listing(12)
        self.assertGreater(n2, n1)
        self.assertEqual(c1, c2, f"shift list queries grew with the rows: {c1} vs {c2}")

    def test_TC_SHIFT_PERF_07_list_rows_match_single_view(self):
        """The batched history rows carry the same cash-outs and handovers as the single-shift view."""
        r = self.c.post(f"/api/shifts/{self.shift_id}/cash-out", headers=self.h,
                        json={"amount": 15, "category": "other", "description": "tape"})
        self.assertEqual(r.status_code, 200, r.text)
        cur = self.c.get("/api/shifts/current", headers=self.h).json()["shift"]
        row = next(s for s in self.c.get("/api/shifts?limit=50", headers=self.h).json() if s["id"] == self.shift_id)
        self.assertTrue(cur["cash_outs"])
        self.assertEqual(row["cash_outs"], cur["cash_outs"])
        self.assertEqual(row["handovers"], cur["handovers"])

    def test_TC_SHIFT_PERF_04_figures_still_exact(self):
        sh, _c = self._count()
        fig = sh["figures"]
        self.assertAlmostEqual(sum(x["net"] for x in sh["by_person"]), fig["expected_cash"] - sh["opening_cash"], places=2)
        self.assertGreater(fig["invoices"], 0)


if __name__ == "__main__":
    unittest.main()
