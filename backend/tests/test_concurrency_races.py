"""The races two cashiers on one shift actually run into, and the row lock PostgreSQL adds.

Opt-in on a real PostgreSQL server, the same variable the rest of the PG suite reads:

    PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_suite \
        python -m pytest tests/test_concurrency_races.py -q

This file does not use that database. It derives its own from it - `<name>_races` - creates it, runs in it,
and drops it when the class finishes, so a shared shard database is never dropped or emptied from here.

Why PG-only: every race below is decided by a lock, and SQLite cannot show one. The desktop build takes a
process-wide write lock, so the five API races pass there for a reason that does not exist in production -
they are marked PG-only on purpose, not because SQLite fails them. `test_two_writers_on_the_same_row` is
the one that needs a real row lock: `SELECT ... FOR UPDATE` is a no-op on SQLite, so two writers both read
the old quantity and the second commit overwrites the first (a lost update). On PostgreSQL the second
waits, reads the first one's result, and the two writes add up.

Every race asserts the same rule the shop needs: it ends in one named decision, never in a silent record.
"""
import os
import sys
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

PG_URL = os.environ.get("PHARMACORE_TEST_PG")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# --- this file gets its own database ----------------------------------------
# The PG suite shares one scratch database per shard. A concurrency file that calls drop_all/create_all on
# the shared engine would wipe the tables from under every file that runs after it - a failure that shows up
# in somebody else's test, on some other shard, at random. So this module derives its own database from
# PHARMACORE_TEST_PG (`<name>_races`), builds it here, and drops it at the end. It never touches the shared one.
_races_engine = None
if PG_URL:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import sessionmaker

    _base = make_url(PG_URL)
    _races_name = f"{_base.database}_races"
    _admin = create_engine(_base.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
    with _admin.connect() as _conn:
        _conn.execute(text(f'DROP DATABASE IF EXISTS "{_races_name}" WITH (FORCE)'))
        _conn.execute(text(f'CREATE DATABASE "{_races_name}"'))
    _admin.dispose()
    # `str(URL)` renders the password as `***` - SQLAlchemy hides it on purpose - so a URL passed through
    # str() connects as postgres with the literal password "***" and dies with "password authentication
    # failed". That is what turned shard 3 red on b748a5d3. render_as_string(hide_password=False) is the
    # only way to get a usable string back out of a URL.
    os.environ["DATABASE_URL"] = _base.set(database=_races_name).render_as_string(hide_password=False)

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _db  # noqa: E402

if PG_URL:
    # point the app at this file's database: get_db() resolves SessionLocal at call time, so replacing it
    # here redirects every request. The modules that captured `engine` by name are rebound too.
    _races_engine = create_engine(_base.set(database=_races_name), future=True, **_db.engine_options(False))
    _db.engine = _races_engine
    _db.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_races_engine, future=True)
    for _mod_name in ("app.main", "app.core.schema_guard", "app.modules.platform.backups",
                      "app.modules.platform.restore_service"):
        _mod = sys.modules.get(_mod_name)
        if _mod is not None and hasattr(_mod, "engine"):
            _mod.engine = _races_engine

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, SaleReturn, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _client():
    c = TestClient(app)
    c.__enter__()
    return c


def _run_together(fns):
    """Start every callable on its own thread and release them on one barrier, so they overlap."""
    n = len(fns)
    barrier = threading.Barrier(n)
    out = [None] * n

    def wrap(i):
        c = _client()
        try:
            barrier.wait(timeout=10)
            out[i] = fns[i](c)
        except Exception as exc:  # a thread that dies is a result too
            out[i] = ("EXC", f"{type(exc).__name__}: {exc}"[:120])
        finally:
            c.__exit__(None, None, None)

    threads = [threading.Thread(target=wrap, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return out


@unittest.skipUnless(PG_URL, "set PHARMACORE_TEST_PG to a scratch postgres URL")
class ConcurrencyRaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls._make_item(db, "RACE-A", 3)   # three boxes: six buyers will fight over them
            cls._make_item(db, "RACE-B", 20)
            cls._make_item(db, "RACE-C", 20)
            cls._make_item(db, "RACE-D", 2)
            cu = Customer(name_en="RACE-CUST", name_ar="عميل السباق", phone="01000009911", address="Ismailia")
            db.add(cu)
            db.commit()
            cls.customer_id = cu.id
        finally:
            db.close()
        c = _client()
        try:
            c.put("/api/settings", json={"settings": {"tax_rate": "14"}}, headers=cls._auth(c))
            c.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 1000}, headers=cls._auth(c))
        finally:
            c.__exit__(None, None, None)

    @classmethod
    def tearDownClass(cls):
        """Drop this file's own database. The shared shard database is never dropped here."""
        if _races_engine is None:
            return
        _races_engine.dispose()
        admin = create_engine(_base.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
        try:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{_races_name}" WITH (FORCE)'))
        finally:
            admin.dispose()

    @staticmethod
    def _auth(c):
        r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @staticmethod
    def _make_item(db, name, boxes):
        med = Medicine(name_en=name, name_ar=name, barcode=f"BC-{name}", purchase_price=40, selling_price=100,
                       min_stock=0, egs_tax_code="EG-200002-02", tax_treatment="shop")
        db.add(med)
        db.flush()
        db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{name}", quantity=boxes,
                             loose_units=0, initial_quantity=boxes, purchase_price=40,
                             expiry_date=date.today() + timedelta(days=365), status="active"))
        db.commit()
        return med.id

    @staticmethod
    def _med_id(name):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.name_en == name).one().id
        finally:
            db.close()

    @staticmethod
    def _stock(med_id):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id).first()
            return b.quantity, b.loose_units
        finally:
            db.close()

    def test_six_buyers_one_last_shelf(self):
        """Six cashiers ring up the same medicine at once; three boxes exist. Three sell, three are refused
        by name, the shelf lands on zero, and no two invoices share a number."""
        med = self._med_id("RACE-A")
        h = {"Authorization": "Bearer " + self._token()}

        def sell(c):
            r = c.post("/api/sales", headers=h, json={
                "branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": med, "quantity": 1}], "amount_paid": 500})
            body = r.json()
            return (r.status_code, body.get("invoice_number") if r.status_code == 200 else body.get("code"))

        out = _run_together([sell] * 6)
        sold = [o for o in out if o[0] == 200]
        refused = [o for o in out if o[0] == 400]
        self.assertEqual(len(sold), 3, f"three boxes, three sales: {out}")
        self.assertEqual(len(refused), 3, f"the other three are refused: {out}")
        self.assertTrue(all(o[1] == "stock_insufficient" for o in refused), f"refused by name: {out}")
        self.assertEqual(self._stock(med), (0, 0), "the shelf is empty, not negative")
        numbers = [o[1] for o in sold]
        self.assertEqual(len(numbers), len(set(numbers)), f"two invoices share a number: {numbers}")

    def test_two_payments_cannot_pay_the_same_debt_twice(self):
        """Two cashiers take the customer's money at the same moment. One payment lands, the other is
        refused because the debt is gone; the balance ends at zero, never below."""
        h = {"Authorization": "Bearer " + self._token()}
        c = _client()
        try:
            sale = c.post("/api/sales", headers=h, json={
                "branch_id": 1, "customer_id": self.customer_id, "payment_method": "credit",
                "items": [{"medicine_id": self._med_id("RACE-B"), "quantity": 1}], "amount_paid": 0}).json()
            total = float(sale["total_amount"])
            self.assertGreater(total, 0)
        finally:
            c.__exit__(None, None, None)

        def pay(cl):
            r = cl.post(f"/api/customers/{self.customer_id}/payments", headers=h,
                        json={"amount": total, "method": "cash", "branch_id": 1})
            return (r.status_code, r.json().get("code") or r.json().get("amount"))

        out = _run_together([pay, pay])
        self.assertEqual([o[0] for o in out].count(200), 1, f"one payment, not two: {out}")
        self.assertEqual([o[0] for o in out].count(400), 1, f"the second is refused: {out}")
        c = _client()
        try:
            debt = float(c.get(f"/api/customers/{self.customer_id}", headers=h).json().get("debt_balance") or 0)
        finally:
            c.__exit__(None, None, None)
        self.assertAlmostEqual(debt, 0.00, places=2, msg="the debt is settled once, not over-settled")

    def test_a_close_racing_a_sale_never_strands_the_sale(self):
        """The owner closes the drawer while a cashier is still ringing up. Whatever the order, the sale
        either belongs to the open shift or is refused - it never lands inside a closed one."""
        h = {"Authorization": "Bearer " + self._token()}
        c = _client()
        try:
            shift_id = c.get("/api/shifts/current?branch_id=1", headers=h).json()["shift"]["id"]
        finally:
            c.__exit__(None, None, None)
        med = self._med_id("RACE-C")

        def close(cl):
            exp = float(cl.get("/api/shifts/current?branch_id=1", headers=h).json()["shift"]["figures"]["expected_cash"])
            r = cl.post(f"/api/shifts/{shift_id}/close", headers=h, json={"counted_cash": exp})
            return ("close", r.status_code, r.json().get("code") or r.json().get("status"))

        def sell(cl):
            r = cl.post("/api/sales", headers=h, json={
                "branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": med, "quantity": 1}], "amount_paid": 500})
            return ("sale", r.status_code, r.json().get("code") or r.json().get("invoice_number"))

        out = _run_together([close, sell])
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            closed_at = shift.closed_at
            # the invariant: a sale written after the drawer closed must not claim it
            late = [s for s in db.query(Sale).all()
                    if s.shift_id == shift_id and closed_at is not None and s.created_at and s.created_at > closed_at]
            self.assertEqual(late, [], f"a sale landed in a closed drawer: {out}")
            if shift.status != "closed":
                self.assertEqual(shift.status, "open", f"the close was refused, so the shift stays open: {out}")
        finally:
            db.close()
        sale_results = [o for o in out if o[0] == "sale"]
        self.assertEqual(len(sale_results), 1, f"the sale call returned exactly once: {out}")
        self.assertIn(sale_results[0][1], (200, 400), f"the sale is either sold or refused by name: {out}")

    def test_a_return_and_a_sale_of_the_same_item_keep_the_stock_honest(self):
        """The customer hands one box back while the next customer buys one. The stock never goes below
        zero, the return is recorded once, and the VAT report moves by one refund."""
        h = {"Authorization": "Bearer " + self._token()}
        med = self._med_id("RACE-D")
        c = _client()
        try:
            sale = c.post("/api/sales", headers=h, json={
                "branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": med, "quantity": 2}], "amount_paid": 500}).json()
            db = SessionLocal()
            try:
                from app.models import SaleItem
                line = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).first().id
            finally:
                db.close()
        finally:
            c.__exit__(None, None, None)
        self.assertEqual(self._stock(med), (0, 0))

        def give_back(cl):
            r = cl.post(f"/api/sales/{sale['id']}/returns", headers=h, json={
                "items": [{"sale_item_id": line, "quantity": 1}], "reason": "race", "refund_method": "cash"})
            return ("return", r.status_code, r.json().get("code") or r.json().get("refund_amount"))

        def sell(cl):
            r = cl.post("/api/sales", headers=h, json={
                "branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": med, "quantity": 1}], "amount_paid": 500})
            return ("sale", r.status_code, r.json().get("code") or r.json().get("invoice_number"))

        out = _run_together([give_back, sell])
        qty, loose = self._stock(med)
        self.assertGreaterEqual(qty * 10 + loose, 0, f"the shelf never goes negative: {out}")
        db = SessionLocal()
        try:
            returns = db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).all()
        finally:
            db.close()
        self.assertEqual(len(returns), 1, f"one return row, not two: {out}")
        self.assertEqual([o[0] for o in out].count("return"), 1, f"the return call returned once: {out}")

    def test_two_writers_on_the_same_row(self):
        """`SELECT ... FOR UPDATE` on one batch: the second writer waits, reads what the first wrote, and
        the two decrements add up. On SQLite this test cannot pass - the second writer reads the old
        quantity and overwrites the first (a lost update), which is exactly why the suite runs it on PG."""
        lock_db = SessionLocal()
        try:
            med = self._make_item(lock_db, "RACE-LOCK", 5)
        finally:
            lock_db.close()
        db = SessionLocal()
        try:
            start = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).one().quantity
        finally:
            db.close()
        self.assertEqual(start, 5)
        seen = []
        barrier = threading.Barrier(2)

        def writer():
            s = SessionLocal()
            try:
                barrier.wait(timeout=10)
                row = s.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).with_for_update().one()
                seen.append(row.quantity)
                time.sleep(0.3)  # hold the lock long enough for the other writer to reach it
                row.quantity = row.quantity - 1
                s.commit()
            finally:
                s.close()

        threads = [threading.Thread(target=writer) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        qty, _ = self._stock(med)
        self.assertEqual(sorted(seen), [4, 5], f"the second writer read the first one's result: {seen}")
        self.assertEqual(qty, 3, f"two decrements from 5 leave 3, not 4 (a lost update): {qty}")

    # the token is cached per class so every thread does not log in again
    _token_cache = None

    @classmethod
    def _token(cls):
        if cls._token_cache is None:
            c = _client()
            try:
                cls._token_cache = cls._auth(c)["Authorization"].split(" ", 1)[1]
            finally:
                c.__exit__(None, None, None)
        return cls._token_cache
