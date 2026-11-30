"""Cash registers: a branch can run one drawer or several at the same time.

A single-drawer branch must keep working exactly as before, and two drawers open at once must never share a
cash count. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_registers_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'registers.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import importlib  # noqa: E402

from alembic.migration import MigrationContext  # noqa: E402
from alembic.operations import Operations  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core import clock, db_constraints as dc  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Register, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123")}


class RegisterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        cls.branch = None
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            if role == "cashier":
                cls.branch = r.json()["user"]["branch_id"]
        cls.uid = {}
        db = SessionLocal()
        try:
            from app.models import User
            for u in db.query(User).all():
                cls.uid[u.username] = u.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def reset(self):
        """A clean shop for every test: no shift, no extra drawer, no sale carrying a shift id from an old one."""
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    def registers(self):
        return {r["name"]: r for r in self.call("admin", "GET", "/api/registers").json()}

    def cash_sale(self, role="cashier"):
        db = SessionLocal()
        try:
            batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                     .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active",
                             MedicineBatch.quantity > 5, MedicineBatch.expiry_date > clock.today(),
                             Medicine.requires_prescription == False).first())  # noqa: E712
            med_id = batch.medicine_id
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000}
        r = self.call(role, "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ---------- one drawer: nothing changes
    def test_single_drawer_branch_works_as_before(self):
        self.reset()
        self.assertEqual(list(self.registers()), ["Main"])

        r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["register_name"], "Main")
        sale = self.cash_sale()
        # a second shift on the same drawer is still refused, without naming the drawer
        r = self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 1})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "shift_already_open")

        current = self.call("admin", "GET", "/api/shifts/current").json()
        self.assertAlmostEqual(current["shift"]["figures"]["expected_cash"], 100 + sale["total_amount"], places=2)
        self.assertEqual(len(current["open_shifts"]), 1)
        self.assertEqual(current["registers"][0]["name"], "Main")

    # ---------- two drawers: two separate cash counts
    def test_two_drawers_keep_their_own_money(self):
        self.reset()
        main = self.registers()["Main"]["id"]
        r = self.call("admin", "POST", "/api/registers", {"name": "Counter 2"})
        self.assertEqual(r.status_code, 200, r.text)
        second = r.json()["id"]

        first_shift = self.call("shift_manager", "POST", "/api/shifts/open",
                                {"opening_cash": 100, "register_id": main,
                                 "member_ids": [self.uid["cashier"]]}).json()
        r = self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 200, "register_id": second})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["register_name"], "Counter 2")
        second_shift = r.json()

        cashier_sale = self.cash_sale("cashier")      # the cashier works the first drawer
        pharmacy_sale = self.cash_sale("pharmacist")  # the pharmacist works the second one

        rows = {s["id"]: s for s in self.call("admin", "GET", "/api/shifts").json()}
        self.assertEqual(rows[first_shift["id"]]["register_name"], "Main")
        self.assertEqual(rows[second_shift["id"]]["register_name"], "Counter 2")

        # the drawer a sale went through is recorded on the sale itself
        db = SessionLocal()
        try:
            from app.models import Sale
            tagged = db.query(Sale).filter(Sale.id.in_([cashier_sale["id"], pharmacy_sale["id"]])).all()
            self.assertEqual({s.id: s.shift_id for s in tagged},
                             {cashier_sale["id"]: first_shift["id"], pharmacy_sale["id"]: second_shift["id"]})
        finally:
            db.close()

        # each drawer holds only its own sale: counting exactly that leaves no difference
        r2 = self.call("shift_manager", "POST", f"/api/shifts/{first_shift['id']}/close",
                       {"counted_cash": 100 + cashier_sale["total_amount"]})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(len(self.call("admin", "GET", "/api/shifts/current").json()["open_shifts"]), 1)
        r3 = self.call("pharmacist", "POST", f"/api/shifts/{second_shift['id']}/close",
                       {"counted_cash": 200 + pharmacy_sale["total_amount"]})
        self.assertEqual(r3.status_code, 200, r3.text)
        closed = {s["id"]: s for s in self.call("admin", "GET", "/api/shifts").json()}
        self.assertAlmostEqual(closed[first_shift["id"]]["expected_cash"], 100 + cashier_sale["total_amount"], places=2)
        self.assertAlmostEqual(closed[second_shift["id"]]["expected_cash"], 200 + pharmacy_sale["total_amount"], places=2)
        self.assertAlmostEqual(closed[first_shift["id"]]["difference"], 0.0, places=2)
        self.assertAlmostEqual(closed[second_shift["id"]]["difference"], 0.0, places=2)

    def test_cash_expense_leaves_one_drawer_only(self):
        self.reset()
        main = self.registers()["Main"]["id"]
        second = self.call("admin", "POST", "/api/registers", {"name": "Counter 4"}).json()["id"]
        first_shift = self.call("shift_manager", "POST", "/api/shifts/open",
                                {"opening_cash": 100, "register_id": main,
                                 "member_ids": [self.uid["cashier"]]}).json()
        second_shift = self.call("pharmacist", "POST", "/api/shifts/open",
                                 {"opening_cash": 200, "register_id": second}).json()
        sale = self.cash_sale("cashier")
        # the owner records 10 EGP of cash paid out of the second drawer
        exp = {"branch_id": self.branch, "category": "other", "description": "Cleaning", "amount": 10,
               "payment_method": "cash", "shift_id": second_shift["id"]}
        r = self.call("admin", "POST", "/api/finance/expenses", exp)
        self.assertEqual(r.status_code, 200, r.text)
        # a drawer that is not open cannot be named
        bad = dict(exp, shift_id=999999, description="Cleaning two")
        self.assertEqual(self.call("admin", "POST", "/api/finance/expenses", bad).status_code, 400)

        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{first_shift['id']}/close",
                                   {"counted_cash": 100 + sale["total_amount"]}).status_code, 200)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{second_shift['id']}/close",
                                   {"counted_cash": 190}).status_code, 200)
        closed = {s["id"]: s for s in self.call("admin", "GET", "/api/shifts").json()}
        self.assertAlmostEqual(closed[first_shift["id"]]["expected_cash"], 100 + sale["total_amount"], places=2)
        self.assertAlmostEqual(closed[first_shift["id"]]["difference"], 0.0, places=2)
        self.assertAlmostEqual(closed[second_shift["id"]]["expected_cash"], 190.0, places=2)
        self.assertAlmostEqual(closed[second_shift["id"]]["difference"], 0.0, places=2)

    def test_sale_without_a_drawer_of_his_own_is_refused(self):
        self.reset()
        main = self.registers()["Main"]["id"]
        second = self.call("admin", "POST", "/api/registers", {"name": "Counter 3"}).json()["id"]
        self.assertEqual(self.call("shift_manager", "POST", "/api/shifts/open",
                                   {"opening_cash": 0, "register_id": main}).status_code, 200)
        self.assertEqual(self.call("pharmacist", "POST", "/api/shifts/open",
                                   {"opening_cash": 0, "register_id": second}).status_code, 200)
        db = SessionLocal()
        try:
            batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                     .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.quantity > 5,
                             MedicineBatch.expiry_date > clock.today(),
                             Medicine.requires_prescription == False).first())  # noqa: E712
            med_id = batch.medicine_id
        finally:
            db.close()
        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                       "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_ambiguous")

    def test_only_the_owner_adds_a_drawer_and_names_are_unique(self):
        self.reset()
        self.registers()  # the branch's "Main" drawer exists
        self.assertEqual(self.call("assistant", "POST", "/api/registers", {"name": "Back"}).status_code, 403)
        self.assertEqual(self.call("admin", "POST", "/api/registers", {"name": "Main"}).status_code, 409)
        self.assertEqual(self.call("admin", "POST", "/api/registers", {"name": "  "}).status_code, 400)

    def test_a_shift_on_an_unknown_drawer_is_refused(self):
        self.reset()
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 0, "register_id": 99999})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "register_not_found")


class RegisterMigrationTests(unittest.TestCase):
    """Revision 0039 on the schema a shop has before it: the drawers, the backfill and the new guard.

    The migration is run on a small hand-built schema (branches, shifts, sales, returns, payments) rather than
    through `alembic upgrade head`, because a database built from scratch already carries today's models from the
    0001 baseline and would have nothing to backfill.
    """

    def setUp(self):
        self.conn = create_engine(f"sqlite:///{(TMP / (Path(tempfile.mkdtemp()).name + '.db')).as_posix()}")
        with self.conn.begin() as c:
            c.exec_driver_sql("CREATE TABLE branches (id INTEGER PRIMARY KEY, name_en TEXT, name_ar TEXT, code TEXT)")
            c.exec_driver_sql("CREATE TABLE shifts (id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL, opened_by INTEGER, "
                              "opened_at TEXT, opening_cash NUMERIC, status TEXT)")
            c.exec_driver_sql("CREATE TABLE sales (id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL, created_at TEXT, status TEXT)")
            c.exec_driver_sql("CREATE TABLE sale_returns (id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL, created_at TEXT)")
            c.exec_driver_sql("CREATE TABLE customer_payments (id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL, created_at TEXT)")
            # the guard revision 0004 created
            c.exec_driver_sql("CREATE UNIQUE INDEX uq_shifts_one_open_per_branch ON shifts (branch_id) WHERE status = 'open'")
            c.exec_driver_sql("INSERT INTO branches VALUES (1,'A','أ','A1'), (2,'B','ب','B1')")
            c.exec_driver_sql("INSERT INTO shifts (id, branch_id, opened_by, opened_at, opening_cash, status) "
                              "VALUES (1,1,1,'2026-11-27 08:00:00',0,'closed'), (2,2,1,'2026-11-27 09:00:00',0,'open')")

    def tearDown(self):
        self.conn.dispose()

    def run_revision(self, direction):
        module = importlib.import_module("migrations.versions.0039_registers")
        with self.conn.begin() as c:
            context = MigrationContext.configure(c)
            with Operations.context(context):
                getattr(module, direction)()

    def indexes(self):
        return {i["name"]: i for i in inspect(self.conn).get_indexes("shifts")}

    def test_upgrade_adds_drawers_and_tags_existing_shifts(self):
        self.run_revision("upgrade")
        with self.conn.connect() as c:
            regs = c.execute(text("SELECT id, branch_id, name, is_active FROM registers ORDER BY branch_id")).all()
            self.assertEqual([(r[1], r[2]) for r in regs], [(1, "Main"), (2, "Main")])
            self.assertTrue(all(r[3] for r in regs))
            main = {r[1]: r[0] for r in regs}
            self.assertEqual(dict(c.execute(text("SELECT id, register_id FROM shifts")).all()), {1: main[1], 2: main[2]})
            for table in ("sales", "sale_returns", "customer_payments"):
                self.assertIn("shift_id", {col["name"] for col in inspect(self.conn).get_columns(table)})
        names = self.indexes()
        self.assertIn(dc.REGISTER_SHIFT_INDEX, names)
        self.assertIn(dc.SHIFT_INDEX, names)
        self.assertNotIn("register_id", names[dc.SHIFT_INDEX]["column_names"])  # the old guard now only covers unassigned shifts

        # one open shift per drawer, and a second drawer may open at the same time
        with self.conn.begin() as c:
            c.exec_driver_sql("UPDATE shifts SET status='closed' WHERE id=2")
            c.exec_driver_sql("INSERT INTO shifts (id, branch_id, register_id, opened_by, opened_at, opening_cash, status) "
                              "VALUES (3,1,%d,1,'2026-11-27 10:00:00',0,'open')" % main[1])
        with self.assertRaises(Exception):
            with self.conn.begin() as c:
                c.exec_driver_sql("INSERT INTO shifts (id, branch_id, register_id, opened_by, opened_at, opening_cash, status) "
                                  "VALUES (4,1,%d,1,'2026-11-27 11:00:00',0,'open')" % main[1])
        with self.conn.begin() as c:
            c.exec_driver_sql("INSERT INTO registers (id, branch_id, name, is_active) VALUES (9,1,'Counter 2',1)")
            c.exec_driver_sql("INSERT INTO shifts (id, branch_id, register_id, opened_by, opened_at, opening_cash, status) "
                              "VALUES (5,1,9,1,'2026-11-27 11:00:00',0,'open')")

    def test_downgrade_puts_the_old_guard_back(self):
        self.run_revision("upgrade")
        self.run_revision("downgrade")
        self.assertNotIn("registers", set(inspect(self.conn).get_table_names()))
        self.assertNotIn("shift_id", {col["name"] for col in inspect(self.conn).get_columns("sales")})
        self.assertNotIn("register_id", {col["name"] for col in inspect(self.conn).get_columns("shifts")})
        self.assertIn(dc.SHIFT_INDEX, self.indexes())
        self.assertNotIn(dc.REGISTER_SHIFT_INDEX, self.indexes())


if __name__ == "__main__":
    unittest.main()
