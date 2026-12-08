"""A cash row with no drawer named must not be charged to every drawer that happens to be open.

With two drawers open in one branch the drawer read model counted an untagged cash row by branch and window, so one
office cash expense came out of both drawers: the branch's expected cash fell twice for money that left once, and the
tills closed over by money that was never in them. Untagged cash now belongs to no drawer while several are open, and
the daily closing reports it as cash outside the drawers. Isolated DB."""
import os
import sys
import tempfile
import unittest
import uuid
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_untagmd_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'u.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Shift, ShiftMember, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import drawer_segment, figures_by_person, shift_figures  # noqa: E402


class UntaggedCashMultiDrawerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.branch = 1
            sup = db.query(Supplier).first()
            if sup is None:
                sup = Supplier(name_en="Probe Supplier", name_ar="مورد", balance_due=1000.0)
                db.add(sup)
            sup.balance_due = 1000.0
            db.commit()
            cls.supplier_id = sup.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123"),
                             "cash": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            for s in db.query(Shift).filter(Shift.status == "open").all():
                s.status = "closed"
                s.closed_at = clock.now()
            db.commit()
        finally:
            db.close()

    def expense(self, amount, headers="admin", **kw):
        r = self.c.post("/api/finance/expenses", headers=self.h[headers],
                        json={"branch_id": self.branch, "category": "other", "description": f"office {amount}",
                              "amount": amount, "payment_method": "cash", **kw})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def open_two_drawers(self):
        regs = self.c.get("/api/registers", headers=self.h["admin"], params={"branch_id": self.branch}).json()
        main_id = regs[0]["id"]
        # a fresh name every case: the register rows of the earlier cases stay in this shared database
        name = "Window " + uuid.uuid4().hex[:6]
        reg2 = self.c.post("/api/registers", headers=self.h["admin"],
                           json={"branch_id": self.branch, "name": name}).json()["id"]
        a = self.c.post("/api/shifts/open", headers=self.h["pharm"],
                        json={"branch_id": self.branch, "register_id": main_id, "opening_cash": 100})
        b = self.c.post("/api/shifts/open", headers=self.h["cash"],
                        json={"branch_id": self.branch, "register_id": reg2, "opening_cash": 200})
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(b.status_code, 200, b.text)
        return a.json()["id"], b.json()["id"]

    def open_one_drawer(self):
        regs = self.c.get("/api/registers", headers=self.h["admin"], params={"branch_id": self.branch}).json()
        a = self.c.post("/api/shifts/open", headers=self.h["pharm"],
                        json={"branch_id": self.branch, "register_id": regs[0]["id"], "opening_cash": 100})
        self.assertEqual(a.status_code, 200, a.text)
        return a.json()["id"]

    def figures(self, *shift_ids):
        db = SessionLocal()
        try:
            return [shift_figures(db, db.get(Shift, sid)) for sid in shift_ids]
        finally:
            db.close()

    def closing(self):
        return self.c.get(f"/api/finance/daily-closing?day={clock.today().isoformat()}", headers=self.h["admin"]).json()

    def test_a_office_cash_expense_is_not_charged_to_every_open_drawer(self):
        a, b = self.open_two_drawers()
        before = self.figures(a, b)
        before_close = self.closing()["reconciliation"]
        self.expense(50)
        after = self.figures(a, b)
        for i in (0, 1):
            self.assertEqual(Decimal(str(after[i]["expected_cash"])), Decimal(str(before[i]["expected_cash"])),
                             f"drawer {i} was charged for an office expense it never paid")
            self.assertEqual(Decimal(str(after[i]["cash_expenses"])), Decimal("0"), after[i])
        # the money is not lost: the day sheet says it left outside the drawers
        rec = self.closing()["reconciliation"]
        self.assertEqual(Decimal(str(rec["cash_expenses_outside_shifts"])) - Decimal(str(before_close["cash_expenses_outside_shifts"])),
                         Decimal("50.00"), rec)
        self.assertEqual(Decimal(str(rec["unexplained_variance"])), Decimal(str(before_close["unexplained_variance"])), rec)
        db = SessionLocal()
        try:
            e = db.query(Expense).order_by(Expense.id.desc()).first()
            self.assertIsNone(e.shift_id, "an expense nobody could attribute must stay untagged")
        finally:
            db.close()

    def test_b_the_drawers_close_over_nothing_for_that_expense(self):
        """Each till is counted with the cash that is really in it: no drawer is short or over for the office expense."""
        before = self.closing()["reconciliation"]
        a, b = self.open_two_drawers()
        self.expense(50)
        # the tills hold exactly their opening cash: nobody sold anything and no drawer paid the expense
        for sid, counted in ((a, 100), (b, 200)):
            cl = self.c.post(f"/api/shifts/{sid}/close", headers=self.h["admin"],
                             json={"counted_cash": counted, "difference_reason": "counted",
                                   "close_reason": "the owner counted the till"})
            self.assertEqual(cl.status_code, 200, cl.text)
        rows = {r["id"]: r for r in self.closing()["shifts"]}
        for sid in (a, b):
            self.assertEqual(Decimal(str(rows[sid]["difference"])), Decimal("0.00"),
                             f"drawer {sid} closed over money it never held: {rows[sid]}")
        rec = self.closing()["reconciliation"]
        self.assertEqual(Decimal(str(rec["unexplained_variance"])), Decimal(str(before["unexplained_variance"])),
                         "one office expense left drawer variance behind")
        self.assertEqual(Decimal(str(rec["cash_expenses_outside_shifts"])) - Decimal(str(before["cash_expenses_outside_shifts"])),
                         Decimal("50.00"), "the expense that no drawer paid is not reported as cash outside the drawers")

    def test_c_a_single_open_drawer_still_carries_the_cash_expense(self):
        a = self.open_one_drawer()
        before = self.figures(a)[0]
        before_out = self.closing()["reconciliation"]["cash_expenses_outside_shifts"]
        self.expense(50)
        after = self.figures(a)[0]
        self.assertEqual(Decimal(str(before["expected_cash"])) - Decimal(str(after["expected_cash"])), Decimal("50.00"),
                         "the only open drawer must carry the cash it paid out")
        self.assertEqual(self.closing()["reconciliation"]["cash_expenses_outside_shifts"], before_out)

    def test_d_a_cash_supplier_payment_nobody_can_attribute_is_not_charged_twice(self):
        a, b = self.open_two_drawers()
        before = self.figures(a, b)
        r = self.c.post("/api/suppliers/payments", headers=self.h["admin"],
                        json={"supplier_id": self.supplier_id, "amount": 70, "payment_method": "cash",
                              "branch_id": self.branch, "reference_no": "probe"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self.figures(a, b)
        for i in (0, 1):
            self.assertEqual(Decimal(str(after[i]["expected_cash"])), Decimal(str(before[i]["expected_cash"])),
                             f"drawer {i} was charged for a supplier payment it never made")
            self.assertEqual(Decimal(str(after[i]["cash_supplier_payments"])), Decimal("0"), after[i])

    def test_e_per_person_still_adds_up_to_the_drawer(self):
        a, b = self.open_two_drawers()
        self.expense(50)
        db = SessionLocal()
        try:
            for sid in (a, b):
                sh = db.get(Shift, sid)
                fig = shift_figures(db, sh)
                _, opening, _stated = drawer_segment(db, sh)
                net = sum((Decimal(str(p["net"])) for p in figures_by_person(db, sh)), Decimal("0"))
                self.assertEqual(net, Decimal(str(fig["expected_cash"])) - Decimal(str(opening)),
                                 f"per-person rows of drawer {sid} do not add up to the drawer")
        finally:
            db.close()
