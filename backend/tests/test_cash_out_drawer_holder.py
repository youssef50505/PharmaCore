"""Cash leaves the drawer of the person who holds it, and the owner's limit is counted on that drawer.

`close_shift` refuses a count from someone who does not hold the drawer, because anyone else counting it would record a
cash difference on a till they never touched. Cash-out is the same act from the other side: a drawer-capable staffer
could take money out of a colleague's till, and the count that would have shown it was then refused. The limit is now
counted per drawer, so a handover does not reset what has already left it. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cashout_holder_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cashout_holder.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CashOutRequest, Expense, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123")}


class CashOutDrawerHolderTests(unittest.TestCase):
    _n = 0

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            from app.models import User
            self.ids = {u.username: u.id for u in db.query(User).all()}
        finally:
            db.close()
        r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"cash_out_approval_threshold": "200"}})
        self.assertEqual(r.status_code, 200, r.text)

    def _register(self, name: str) -> int:
        type(self)._n += 1
        r = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": f"{name} {type(self)._n}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _open(self, role: str, cash: float = 500) -> int:
        r = self.c.post("/api/shifts/open", headers=self.h[role],
                        json={"branch_id": 1, "opening_cash": cash, "register_id": self._register(role)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _expected(self, shift_id: int) -> float:
        """The drawer's expected cash straight from the read model: what the closing count would compare against."""
        from app.modules.pos.shift_read_model import shift_figures
        db = SessionLocal()
        try:
            return float(shift_figures(db, db.get(Shift, shift_id))["expected_cash"])
        finally:
            db.close()

    def _cash_out(self, role: str, shift_id: int, amount: float, description: str = "probe"):
        return self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h[role],
                           json={"category": "supplies", "description": description, "amount": amount, "reference_no": "X1"})

    def test_a_drawer_capable_staffer_cannot_take_cash_out_of_a_colleagues_drawer(self):
        colleagues_shift = self._open("pharmacist")
        self._open("shift")  # a second drawer, so this is not the branch's only one
        before = self._expected(colleagues_shift)

        out = self._cash_out("shift", colleagues_shift, 25)
        self.assertEqual(out.status_code, 403, f"cash must not leave a drawer the caller does not hold: {out.text}")
        self.assertEqual(out.json().get("code"), "shift_not_your_drawer")

        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).filter(Expense.shift_id == colleagues_shift).count(), 0,
                             "no cash-out was recorded on someone else's drawer")
        finally:
            db.close()
        after = self._expected(colleagues_shift)
        self.assertAlmostEqual(after, before, places=2, msg="the drawer's expected cash did not move")

    def test_cash_out_on_your_own_drawer_still_works(self):
        own = self._open("shift")
        out = self._cash_out("shift", own, 25)
        self.assertEqual(out.status_code, 200, out.text)
        self.assertAlmostEqual(out.json()["amount"], 25.0, places=2)

    def test_the_limit_counts_what_left_the_drawer_not_only_what_this_person_took(self):
        drawer = self._open("pharmacist", 500)
        first = self._cash_out("pharmacist", drawer, 150)
        self.assertEqual(first.status_code, 200, first.text)  # under the 200 limit, paid straight out

        expected = self._expected(drawer)
        handed = self.c.post(f"/api/shifts/{drawer}/handover", headers=self.h["pharmacist"],
                             json={"to_user_id": self.ids["shift"], "counted_cash": expected, "difference_reason": "",
                                   "notes": ""})
        self.assertEqual(handed.status_code, 200, handed.text)

        # the pharmacist now holds the drawer; 250.00 has left it, so 100.00 more is above the owner's 200 limit
        second = self._cash_out("shift", drawer, 100, description="after handover")
        self.assertEqual(second.status_code, 200, second.text)
        body = second.json()
        self.assertTrue(body.get("pending"), f"the drawer's total, not just this person's, decides the limit: {body}")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).filter(Expense.shift_id == drawer, Expense.amount == 100).count(), 0,
                             "nothing above the limit was paid out of the drawer")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
