"""A new advance posts its own money movement on its own date: Dr 1300 employee advances, Cr the drawer (cash, the
default) or the bank. Cancelling it before anything was recovered takes the movement out again, and a closed month
refuses both. An advance entered before the columns existed posts nothing and stays manual. Isolated temporary SQLite
database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_advance_booking_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ab.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AccountingPeriodClose, EmployeeAdvance, User  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

AMOUNT = Decimal("600.00")


def lines_of(entry: dict) -> dict:
    return {code: (d, c) for code, d, c in entry["lines"]}


class AdvanceLedgerBooking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.user_id = db.query(User).filter(User.username == "cashier").first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def advance(self, day: str, method: str = "cash", user_id: int = None):
        return self.c.post("/api/advances", headers=self.h,
                           json={"user_id": user_id or self.user_id, "amount": 600.0, "advance_date": day,
                                 "installments": 2, "payment_method": method})

    def entries(self, day: date):
        db = SessionLocal()
        try:
            return [e for e in ledger.journal(db, day.replace(day=1), day) if e["source"] == "advances"]
        finally:
            db.close()

    def balance(self, day: date, code: str):
        db = SessionLocal()
        try:
            tb = ledger.trial_balance(ledger.journal(db, day.replace(day=1), day))
        finally:
            db.close()
        return next((Decimal(str(r["balance"])) for r in tb["accounts"] if r["code"] == code), Decimal("0"))

    def test_a_cash_advance_leaves_the_drawer_into_the_advance_balance(self):
        r = self.advance("2026-11-04")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["payment_method"], "cash")
        self.assertTrue(r.json()["ledger_booked"])
        row = next(e for e in self.entries(date(2026, 11, 4)) if e["memo"] == f"Advance #{r.json()['id']}")
        self.assertEqual(lines_of(row), {"1300": (AMOUNT, Decimal("0")), "1000": (Decimal("0"), AMOUNT)})
        self.assertEqual(self.balance(date(2026, 11, 30), "1300"), AMOUNT)

    def test_b_a_bank_advance_leaves_the_bank_and_the_sheet_still_balances(self):
        r = self.advance("2026-11-05", method="bank_transfer")
        self.assertEqual(r.status_code, 200, r.text)
        row = next(e for e in self.entries(date(2026, 11, 5)) if e["memo"] == f"Advance #{r.json()['id']}")
        self.assertEqual(lines_of(row), {"1300": (AMOUNT, Decimal("0")), "1010": (Decimal("0"), AMOUNT)})
        db = SessionLocal()
        try:
            bs = ledger.balance_sheet(db, date(2026, 11, 30))
        finally:
            db.close()
        self.assertTrue(bs["balanced"])
        self.assertEqual({r["code"]: r["amount"] for r in bs["assets"]}["1300"], 1200.0)  # both advances, 600.00 each

    def test_c_a_closed_month_refuses_the_advance_and_records_nothing(self):
        db = SessionLocal()
        try:
            db.add(AccountingPeriodClose(month="2026-10", closed_by=self.admin_id, note="", summary=json.dumps({})))
            db.commit()
        finally:
            db.close()
        r = self.advance("2026-10-06")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn("2026-10", r.json()["detail"])  # the refusal names the month the owner closed
        db = SessionLocal()
        try:
            self.assertIsNone(db.query(EmployeeAdvance).filter(EmployeeAdvance.advance_date == date(2026, 10, 6)).first())
        finally:
            db.close()

    def test_d_an_advance_entered_before_the_columns_posts_nothing(self):
        r = self.advance("2026-11-07")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            db.get(EmployeeAdvance, r.json()["id"]).ledger_booked = False  # how every older advance looks
            db.commit()
        finally:
            db.close()
        self.assertEqual([e for e in self.entries(date(2026, 11, 7)) if e["memo"] == f"Advance #{r.json()['id']}"], [])

    def test_e_cancelling_before_anything_was_recovered_takes_the_movement_out(self):
        r = self.advance("2026-11-08")
        self.assertEqual(r.status_code, 200, r.text)
        aid = r.json()["id"]
        self.assertEqual(self.balance(date(2026, 11, 30), "1300"), Decimal("1800.00"))  # a + b + this one
        self.assertEqual(self.c.post(f"/api/advances/{aid}/cancel", headers=self.h, json={"reason": "entered twice"}).status_code, 200)
        # the advance never happened: its own cash movement is gone again, the two before it stay
        self.assertEqual([e for e in self.entries(date(2026, 11, 8)) if e["memo"] == f"Advance #{aid}"], [])
        self.assertEqual(self.balance(date(2026, 11, 30), "1300"), Decimal("1200.00"))

    def test_f_cancelling_in_a_closed_month_is_refused_and_names_the_lock(self):
        r = self.advance("2026-09-09")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            db.add(AccountingPeriodClose(month="2026-09", closed_by=self.admin_id, note="", summary=json.dumps({})))
            db.commit()
        finally:
            db.close()
        r = self.c.post(f"/api/advances/{r.json()['id']}/cancel", headers=self.h, json={"reason": "mistake"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn("2026-09", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
