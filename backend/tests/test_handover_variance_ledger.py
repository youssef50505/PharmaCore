"""A drawer counted at a handover reconciles the books the same way a closing count does.

The shift's expected cash restarts from the handover's counted amount, so a shortage or overage at that
moment never shows in the shift's own closing difference. If the ledger only posts the closing difference,
the books keep cash the drawer does not have: a sale of 68 with 10 missing at the handover leaves 68 in the
cash account while the drawer holds 58. These tests hold the ledger to the physical drawer.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_handovervar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Shift, ShiftHandover, ShiftMember, User  # noqa: E402
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    return {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}


def cash_balance(db, first, last, branch_id=None) -> Decimal:
    tb = trial_balance(journal(db, first, last, branch_id=branch_id))
    row = next((a for a in tb["accounts"] if str(a.get("code")) == "1000"), None)
    return Decimal(str(row["balance"])) if row else Decimal("0")


class HandoverVarianceLedgerTests(unittest.TestCase):
    """The posting rule, on handover rows placed directly."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftHandover).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            staff = db.query(User).filter(User.username == "shift").first()
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.b1 = branches[0].id
            cls.b2 = branches[1].id if len(branches) > 1 else branches[0].id

            def shift(branch, opened, status="closed", closed=None, difference=0.0):
                row = Shift(branch_id=branch, opened_by=admin.id, opened_at=opened, opening_cash=100.0,
                            status=status, notes="", difference_reason="counted")
                if closed is not None:
                    row.closed_by, row.closed_at = admin.id, closed
                    row.expected_cash, row.counted_cash, row.difference = 100.0, 100.0 + difference, difference
                db.add(row)
                db.flush()
                return row

            # a handover 10 short, and the shift later closes with no difference of its own
            s1 = shift(cls.b1, datetime(2019, 8, 10, 8, 0), closed=datetime(2019, 8, 10, 22, 0))
            db.add(ShiftHandover(shift_id=s1.id, from_user_id=admin.id, to_user_id=staff.id,
                                 counted_cash=90.0, expected_cash=100.0, difference=-10.0,
                                 reason="coins missing", created_at=datetime(2019, 8, 10, 14, 0)))
            # a handover 7 over in the other branch
            s2 = shift(cls.b2, datetime(2019, 8, 10, 8, 0), closed=datetime(2019, 8, 10, 23, 0))
            db.add(ShiftHandover(shift_id=s2.id, from_user_id=admin.id, to_user_id=staff.id,
                                 counted_cash=107.0, expected_cash=100.0, difference=7.0,
                                 reason="extra change", created_at=datetime(2019, 8, 10, 15, 0)))
            # a handover that counted exactly right posts nothing
            s3 = shift(cls.b1, datetime(2019, 8, 11, 8, 0), status="open")
            db.add(ShiftHandover(shift_id=s3.id, from_user_id=admin.id, to_user_id=staff.id,
                                 counted_cash=100.0, expected_cash=100.0, difference=0.0,
                                 reason="", created_at=datetime(2019, 8, 11, 14, 0)))
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _entries(self, branch_id=None):
        db = SessionLocal()
        try:
            return [e for e in journal(db, date(2019, 8, 1), date(2019, 8, 31), branch_id=branch_id)
                    if e["source"] == "handover_variance"]
        finally:
            db.close()

    def test_a_handover_shortage_posts_6600_against_cash(self):
        entries = self._entries(branch_id=self.b1)
        short = next(e for e in entries if "shortage" in e["memo"])
        self.assertEqual(short["date"], date(2019, 8, 10))
        self.assertEqual([(a, float(d), float(c)) for a, d, c in short["lines"]],
                         [("6600", 10.0, 0.0), ("1000", 0.0, 10.0)])

    def test_a_handover_overage_posts_cash_against_4700(self):
        entries = self._entries(branch_id=self.b2)
        over = next(e for e in entries if "overage" in e["memo"])
        self.assertEqual([(a, float(d), float(c)) for a, d, c in over["lines"]],
                         [("1000", 7.0, 0.0), ("4700", 0.0, 7.0)])

    def test_a_handover_that_counted_right_posts_nothing(self):
        self.assertEqual(len(self._entries(branch_id=self.b1)), 1)  # the shortage only

    def test_branch_filter_sees_only_its_own_handovers(self):
        self.assertEqual(len(self._entries(branch_id=self.b1)), 1)
        self.assertEqual(len(self._entries(branch_id=self.b2)), 1)
        self.assertEqual(len(self._entries()), 2)

    def test_the_journal_stays_balanced(self):
        db = SessionLocal()
        try:
            tb = trial_balance(journal(db, date(2019, 8, 1), date(2019, 8, 31)))
            self.assertAlmostEqual(tb["total_debit"], tb["total_credit"], places=2)
        finally:
            db.close()


class HandoverVarianceMoneyTests(unittest.TestCase):
    """End to end: what the books say the drawer holds after a handover must be what the drawer holds."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftHandover).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                             Medicine.controlled_class == "", Medicine.selling_price > 0).first())
            cls.med_id, cls.price = med.id, float(med.selling_price)
            cls.staff_id = db.query(User).filter(User.username == "shift").first().id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app_import())
        cls.admin = login(cls.c, "admin", "admin123")
        cls.ph = login(cls.c, "pharmacist", "pharma123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_books_cash_matches_the_drawer_after_a_handover_shortage(self):
        shift = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 0}).json()
        db = SessionLocal()
        try:
            before = cash_balance(db, sale_day(), sale_day(), branch_id=1)
        finally:
            db.close()
        sale = self.c.post("/api/sales", headers=self.ph, json={
            "branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 1}],
            "payment_method": "cash", "amount_paid": self.price}).json()
        self.assertEqual(float(sale["total_amount"]), self.price)

        # the outgoing person counts 10 short and the next person takes over
        r = self.c.post(f"/api/shifts/{shift['id']}/handover", headers=self.admin, json={
            "to_user_id": self.staff_id, "counted_cash": self.price - 10,
            "difference_reason": "ten pounds missing at handover"})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.c.get("/api/finance/daily-closing", headers=self.admin).json()
        rows = rows["shifts"] if isinstance(rows, dict) and "shifts" in rows else rows
        drawer = next(x for x in rows if x["id"] == shift["id"])
        self.assertEqual(float(drawer["expected_cash"]), self.price - 10)

        # the next person closes on the money he actually has: the shift's own difference is zero
        closed = self.c.post(f"/api/shifts/{shift['id']}/close", headers=self.admin,
                             json={"counted_cash": drawer["expected_cash"],
                                   "close_reason": "the owner counted the till"}).json()
        self.assertEqual(float(closed["difference"]), 0.0)

        db = SessionLocal()
        try:
            after = cash_balance(db, sale_day(), sale_day(), branch_id=1)
        finally:
            db.close()
        # the drawer moved by the sale minus the 10 that went missing, so the books must move the same way
        self.assertEqual(after - before, Decimal(str(self.price - 10)),
                         "books cash must equal the drawer after a handover shortage")


def app_import():
    from app.main import app
    return app


def sale_day():
    from app.core import clock
    return clock.today()


if __name__ == "__main__":
    unittest.main()
