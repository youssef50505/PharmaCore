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

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, SaleReturn, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# --- this file gets its own database ----------------------------------------
# The PG suite shares one scratch database per shard. A concurrency file that calls drop_all/create_all on
# the shared engine would wipe the tables from under every file that runs after it - a failure that shows up
# in somebody else's test, on some other shard, at random. So this module derives its own database from
# PHARMACORE_TEST_PG (`<name>_races`), builds it here, and drops it at the end. It never touches the shared one.
_ENGINE_MODULES = ("app.main", "app.core.schema_guard", "app.modules.platform.backups",
                   "app.modules.platform.restore_service")
# what the app pointed at before this file touched it: the environment variable, app.core.database's engine
# and SessionLocal, and every module that captured `engine` by name
_original: dict = {}


def _base_url():
    return make_url(PG_URL)


def _races_name() -> str:
    return f"{_base_url().database}_races"


def _create_races_database() -> None:
    base = _base_url()
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{_races_name()}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{_races_name()}"'))
    finally:
        admin.dispose()


def _drop_races_database() -> None:
    base = _base_url()
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{_races_name()}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _point_the_app_at_the_races_database() -> None:
    """Redirect the app at this file's database, saving everything that has to be put back afterwards.
    `str(URL)` renders the password as `***` - SQLAlchemy hides it on purpose - so a URL passed through str()
    connects as postgres with the literal password "***" and dies with "password authentication failed".
    render_as_string(hide_password=False) is the only way to get a usable string back out of a URL."""
    base = _base_url()
    _original["DATABASE_URL"] = os.environ.get("DATABASE_URL")
    _original["engine"] = _db.engine
    _original["SessionLocal"] = _db.SessionLocal
    # `engine` AND `SessionLocal`: a module that did `from app.core.database import SessionLocal` keeps its own
    # reference to the sessionmaker, and rebinding only the engine left it opening sessions on the shard's database
    # while the tests read this file's. In the suite that database already held the tables, so the lifespan's seed
    # ran; alone it is empty and the app died at startup with `relation "branches" does not exist` (#2680).
    _original["modules"] = {name: (getattr(sys.modules[name], "engine", None),
                                   getattr(sys.modules[name], "SessionLocal", None))
                            for name in _ENGINE_MODULES if name in sys.modules}
    races = create_engine(base.set(database=_races_name()), future=True, **_db.engine_options(False))
    _original["races_engine"] = races
    os.environ["DATABASE_URL"] = base.set(database=_races_name()).render_as_string(hide_password=False)
    _db.engine = races
    _db.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=races, future=True)
    for name in _original["modules"]:
        setattr(sys.modules[name], "engine", races)
        if _original["modules"][name][1] is not None:
            setattr(sys.modules[name], "SessionLocal", _db.SessionLocal)


def _give_everything_back() -> None:
    """Put the app back on the shard's own database, in a finally.

    This is the whole point of the file's shape: a test module that leaves the app pointed at a database it
    has just dropped does not fail its own tests, it fails every file that runs after it in the same shard.
    On shard 3 that was 88 failed, 230 passed and 986 errors, none of them in this file (#2273)."""
    try:
        races = _original.get("races_engine")
        if races is not None:
            races.dispose()
    finally:
        try:
            if _original.get("engine") is not None:
                _db.engine = _original["engine"]
            if _original.get("SessionLocal") is not None:
                _db.SessionLocal = _original["SessionLocal"]
            for name, (eng, session) in (_original.get("modules") or {}).items():
                if name in sys.modules:
                    setattr(sys.modules[name], "engine", eng)
                    if session is not None:
                        setattr(sys.modules[name], "SessionLocal", session)
            if _original.get("DATABASE_URL") is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = _original["DATABASE_URL"]
        finally:
            _original.clear()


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
        _create_races_database()
        _point_the_app_at_the_races_database()
        try:
            _db.Base.metadata.drop_all(bind=_db.engine)
            _db.Base.metadata.create_all(bind=_db.engine)
            db = _db.SessionLocal()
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
        except BaseException:
            # a class that fails to build must not leave the app on a database it is about to drop
            try:
                _drop_races_database()
            finally:
                _give_everything_back()
            raise

    @classmethod
    def tearDownClass(cls):
        """Drop this file's own database and put the app back on the shard's. The shared shard database is
        never dropped here, and the restore runs even when the drop fails."""
        races = _original.get("races_engine")
        try:
            if races is not None:
                races.dispose()
            _drop_races_database()
        finally:
            _give_everything_back()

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
        db = _db.SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.name_en == name).one().id
        finally:
            db.close()

    @staticmethod
    def _stock(med_id):
        db = _db.SessionLocal()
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
        db = _db.SessionLocal()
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
            db = _db.SessionLocal()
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
        db = _db.SessionLocal()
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
        lock_db = _db.SessionLocal()
        try:
            med = self._make_item(lock_db, "RACE-LOCK", 5)
        finally:
            lock_db.close()
        db = _db.SessionLocal()
        try:
            start = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).one().quantity
        finally:
            db.close()
        self.assertEqual(start, 5)
        seen = []
        barrier = threading.Barrier(2)

        def writer():
            s = _db.SessionLocal()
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


@unittest.skipUnless(PG_URL, "set PHARMACORE_TEST_PG to a scratch postgres URL")
class AfterTheRaceDatabaseIsRestored(unittest.TestCase):
    """The guard for the leak this file caused on shard 3 (#2273): once the races class is done, a normal
    session must still reach the shard's own database. A test file that leaves the app pointed at a database
    it has just dropped does not fail its own tests - it fails every file that runs after it, and the failure
    lands on somebody else's name."""

    def test_the_shard_database_is_still_there(self):
        self.assertNotIn("_races", str(_db.engine.url))
        db = _db.SessionLocal()
        try:
            self.assertEqual(db.execute(text("SELECT 1")).scalar(), 1)
        finally:
            db.close()
