"""The supplier statement must add up: opening balance + received purchases - payments (+ other adjustments) = balance due.

Before this, a shop that entered a first-day opening balance for a supplier saw "purchased 0.00, paid 0.00, balance due
4,300.00" with nothing on the screen explaining the difference, because the opening balance lives in the supplier's
balance and in the opening ledger totals but the statement never showed it.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stopen_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, Supplier, User  # noqa: E402

pytestmark = pytest.mark.skipif(os.environ.get("PYTEST_XDIST_WORKER") is not None,
                                reason="single-process only: setUpClass rebuilds the shared database")

AS_OF = "2026-12-01"


class SupplierStatementOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
            db.add(b)
            db.flush()
            db.add(User(username="admin", full_name_en="O", full_name_ar="م", password_hash=hash_password("admin123"), role="admin", branch_id=b.id))
            db.add_all([
                Supplier(name_en="Opening Supplier", name_ar="مورد افتتاحي", balance_due=0),
                Supplier(name_en="Hand Typed Supplier", name_ar="مورد يدوي", balance_due=8200),
            ])
            db.commit()
            cls.s_open, cls.s_hand = [s.id for s in db.query(Supplier).order_by(Supplier.id)]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def statement(self, sid):
        r = self.c.get(f"/api/suppliers/{sid}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_opening_balance_shows_on_the_statement_and_it_adds_up(self):
        r = self.c.post("/api/ledger/opening-balances/parties", headers=self.h,
                        json={"as_of": AS_OF, "suppliers": [{"id": self.s_open, "amount": 4300.0}], "customers": []})
        self.assertEqual(r.status_code, 200, r.text)
        st = self.statement(self.s_open)
        self.assertEqual(st["opening_balance"], 4300.0)
        self.assertEqual(st["balance_due"], 4300.0)
        self.assertEqual(st["other_adjustments"], 0.0)
        self.assertAlmostEqual(
            st["opening_balance"] + st["total_purchased"] - st["total_paid"] + st["other_adjustments"],
            st["balance_due"], places=2)

    def test_a_balance_entered_by_hand_is_named_as_an_adjustment(self):
        st = self.statement(self.s_hand)
        self.assertEqual(st["opening_balance"], 0.0)
        self.assertEqual(st["total_purchased"], 0.0)
        self.assertEqual(st["balance_due"], 8200.0)
        self.assertEqual(st["other_adjustments"], 8200.0)
        self.assertAlmostEqual(
            st["opening_balance"] + st["total_purchased"] - st["total_paid"] + st["other_adjustments"],
            st["balance_due"], places=2)


if __name__ == "__main__":
    unittest.main()
