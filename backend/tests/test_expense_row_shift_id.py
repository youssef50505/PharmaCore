"""#1990: the expenses ledger shows the drawer a cash expense left, but the row it reads never carried one, so every
row read "no drawer" and the day's "cash expenses outside any shift" figure had no way to the rows behind it.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exp_row_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'er.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpenseRowShiftId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.branch = db.query(User).filter(User.username == "cashier").first().branch_id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})
        r = cls.c.post("/api/registers", headers=cls.h["admin"], json={"branch_id": cls.branch, "name": "Drawer A"})
        assert r.status_code == 200, r.text
        reg = cls.c.get("/api/registers", headers=cls.h["admin"], params={"branch_id": cls.branch}).json()[0]
        # with no drawer open the cash can only have come from the safe: this is the row the closing figure counts.
        e = cls.c.post("/api/finance/expenses", headers=cls.h["admin"],
                       json={"branch_id": cls.branch, "category": "other", "description": "من الخزنة",
                             "amount": 25, "payment_method": "cash"})
        assert e.status_code == 200, e.text
        s = cls.c.post("/api/shifts/open", headers=cls.h["cashier"],
                       json={"branch_id": cls.branch, "register_id": reg["id"], "opening_cash": 100})
        assert s.status_code == 200, s.text
        cls.shift_id = s.json()["id"]
        e = cls.c.post("/api/finance/expenses", headers=cls.h["admin"],
                       json={"branch_id": cls.branch, "category": "other", "description": "من الدرج",
                             "amount": 25, "payment_method": "cash", "shift_id": cls.shift_id})
        assert e.status_code == 200, e.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self):
        r = self.c.get("/api/finance/expenses", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return {row["description"]: row for row in r.json()["expenses"]}

    def test_the_ledger_row_carries_the_drawer_it_was_booked_against(self):
        rows = self.rows()
        self.assertIn("shift_id", rows["من الدرج"], "the row must say which drawer the cash left")
        self.assertEqual(rows["من الدرج"]["shift_id"], self.shift_id)
        self.assertIsNone(rows["من الخزنة"]["shift_id"], "no drawer named: the safe, and the row says so with null")

    def test_the_summary_the_screen_reads_carries_it_too(self):
        r = self.c.get("/api/finance/summary", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rows = {row["description"]: row for row in r.json()["expenses"]}
        self.assertEqual(rows["من الدرج"]["shift_id"], self.shift_id)
        self.assertIsNone(rows["من الخزنة"]["shift_id"])
