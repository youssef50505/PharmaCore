"""A cash supplier payment comes out of one branch's drawer, not every branch's. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_supbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core import clock  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Shift, ShiftMember, Supplier, SupplierPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SupplierPaymentBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(SupplierPayment).delete()
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
            cls.other = db.query(Branch).filter(Branch.is_main == False).order_by(Branch.id).first().id
            sup = db.query(Supplier).first()
            sup.balance_due = 5000
            cls.sup = sup.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123"), "inventory": ("inventory", "inv123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.s_main = cls.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=cls.h["shift"]).json()["id"]
        # a drawer is open in the other branch too
        db = SessionLocal()
        try:
            owner = db.query(User).filter(User.username == "inventory").first()
            sh = Shift(branch_id=cls.other, opened_by=owner.id, opening_cash=1000, status="open", opened_at=clock.now())
            db.add(sh)
            db.flush()
            db.add(ShiftMember(shift_id=sh.id, user_id=owner.id, is_responsible=True))
            db.commit()
            cls.s_other = sh.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def expected(self, sid):
        from app.modules.pos.shift_read_model import shift_figures as _figures
        db = SessionLocal()
        try:
            return _figures(db, db.query(Shift).filter(Shift.id == sid).first())["expected_cash"]
        finally:
            db.close()

    def test_cash_supplier_payment_only_lowers_its_own_branch_drawer(self):
        before_main, before_other = self.expected(self.s_main), self.expected(self.s_other)
        r = self.c.post("/api/suppliers/payments", headers=self.h["admin"],
                        json={"supplier_id": self.sup, "amount": 300, "payment_method": "cash", "branch_id": self.other})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.expected(self.s_other), before_other - 300, places=2)
        self.assertAlmostEqual(self.expected(self.s_main), before_main, places=2)

    def test_payment_without_branch_uses_the_payers_branch(self):
        r = self.c.post("/api/suppliers/payments", headers=self.h["admin"],
                        json={"supplier_id": self.sup, "amount": 50, "payment_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.query(SupplierPayment).order_by(SupplierPayment.id.desc()).first()
            admin_branch = db.query(User).filter(User.username == "admin").first().branch_id
            self.assertEqual(row.branch_id, admin_branch)
        finally:
            db.close()

    def test_unknown_branch_is_rejected(self):
        r = self.c.post("/api/suppliers/payments", headers=self.h["admin"],
                        json={"supplier_id": self.sup, "amount": 10, "payment_method": "cash", "branch_id": 99999})
        self.assertIn(r.status_code, (400, 404), r.text)

    def test_daily_closing_per_branch_only_counts_its_payments(self):
        from datetime import date
        self.c.post("/api/suppliers/payments", headers=self.h["admin"],
                    json={"supplier_id": self.sup, "amount": 70, "payment_method": "cash", "branch_id": self.other})
        d = clock.today().isoformat()
        get = lambda b: self.c.get(f"/api/finance/daily-closing?day={d}&branch_id={b}", headers=self.h["admin"]).json()["expenses"]
        self.assertGreaterEqual(get(self.other)["supplier_payments_cash"], 70)
        self.assertEqual(get(self.main)["supplier_payments_cash"], 0)


if __name__ == "__main__":
    unittest.main()
