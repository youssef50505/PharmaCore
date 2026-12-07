"""A backdated cash expense belongs to the day the owner put on it, in the day sheet and in the books alike.

The day sheet used to window expenses on the day the row was written while the ledger and the profit and loss read
`expense_date`, so one expense landed on two days and the month the owner files did not match the day the cash was
counted (issue 1334). The sheet now reads the date on the expense, the same basis as the books, and states the rows
written on a day but dated another one instead of dropping them. The drawer keeps the day the cash left it: that money
did leave today's till. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expense_day_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ed.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from sqlalchemy import delete, insert  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Shift, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.daily_closing_service import build_closing, closing_export_rows  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from support import login_headers  # noqa: E402

TODAY = clock.today()
YESTERDAY = TODAY - timedelta(days=1)
LAST_MONTH_END = TODAY.replace(day=1) - timedelta(days=1)
BACKDATED = Decimal("100.00")
LAST_MONTH = Decimal("70.00")


def month_of(day) -> str:
    return f"{day.year:04d}-{day.month:02d}"


class DaySheetExpenseDate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the three days this test reads hold only what it writes itself
            db.query(Expense).filter(Expense.expense_date >= LAST_MONTH_END).delete()
            db.commit()
            admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id = admin.id
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 200})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]
        r = cls.c.post("/api/finance/expenses", headers=cls.h, json={
            "branch_id": cls.branch_id, "category": "other", "description": "backdated cash expense",
            "amount": float(BACKDATED), "payment_method": "cash", "expense_date": YESTERDAY.isoformat()})
        assert r.status_code == 200, r.text
        cls.expense_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def session(self):
        return SessionLocal()

    def test_01_the_sheet_reads_the_date_on_the_expense_not_the_day_it_was_written(self):
        db = self.session()
        try:
            today = build_closing(db, TODAY, self.branch_id)
            back = build_closing(db, YESTERDAY, self.branch_id)
        finally:
            db.close()
        # the day it belongs to carries it
        self.assertEqual(back["expenses"]["count"], 1)
        self.assertEqual(back["expenses"]["total"], float(BACKDATED))
        self.assertEqual(back["expenses"]["basis"], "expense_date")
        # today's sheet does not claim it, and does not drop it either: it names it as written today, dated another day
        self.assertEqual(today["expenses"]["count"], 0)
        self.assertEqual(today["expenses"]["total"], 0.0)
        self.assertEqual(today["expenses"]["written_here_dated_elsewhere"],
                         {"count": 1, "total": float(BACKDATED), "cash": float(BACKDATED)})

    def test_02_the_ledger_and_the_sheet_name_the_same_day_and_amount(self):
        db = self.session()
        try:
            today = [e for e in ledger.journal(db, TODAY, TODAY) if e["source"] == "expenses"]
            back = [e for e in ledger.journal(db, YESTERDAY, YESTERDAY) if e["source"] == "expenses"]
            sheet = build_closing(db, YESTERDAY, self.branch_id)["expenses"]
        finally:
            db.close()
        self.assertEqual(today, [])
        self.assertEqual(len(back), 1)
        entry = back[0]
        self.assertEqual(entry["memo"], f"Expense #{self.expense_id} other")
        debit = sum((d for code, d, _c in entry["lines"] if code == "6900"), Decimal("0"))
        self.assertEqual(debit, BACKDATED)
        self.assertEqual(Decimal(str(sheet["total"])), debit)

    def test_03_the_drawer_keeps_the_day_the_cash_left_it(self):
        db = self.session()
        try:
            figures = shift_figures(db, db.get(Shift, self.shift_id))
            today = build_closing(db, TODAY, self.branch_id)
            # move the row's written day back one day, in this session only: the drawer and the day's recorded cash lose
            # it, while the sheet's expense line stays on the date the owner chose
            exp = db.get(Expense, self.expense_id)
            exp.created_at = exp.created_at - timedelta(days=1)
            db.flush()
            figures_after = shift_figures(db, db.get(Shift, self.shift_id))
            today_after = build_closing(db, TODAY, self.branch_id)
            back_after = build_closing(db, YESTERDAY, self.branch_id)
        finally:
            db.rollback()
            db.close()
        # 200.00 opened, 100.00 of cash walked out today: the drawer is short by it whatever date the row carries
        self.assertEqual(Decimal(str(figures["expected_cash"])), Decimal("100.00"))
        # written on another day, the same 100.00 never left today's drawer and is not in today's recorded cash
        self.assertEqual(Decimal(str(figures_after["expected_cash"])), Decimal("200.00"))
        self.assertEqual(Decimal(str(today_after["reconciliation"]["net_cash_recorded"])),
                         Decimal(str(today["reconciliation"]["net_cash_recorded"])) + BACKDATED)
        # and the expense line follows the date on the row either way
        self.assertEqual(today_after["expenses"]["count"], 0)
        self.assertEqual(back_after["expenses"]["total"], float(BACKDATED))
        # the sheet that leaves the building says where the difference comes from
        rows = closing_export_rows(today, ar=False)
        line = next(r for r in rows if "dated another day" in r[0])
        self.assertEqual(line[1], "100.00")
        self.assertEqual(line[2], "1")

    def test_04_a_month_boundary_expense_names_one_day_in_the_sheet_the_ledger_and_the_profit_and_loss(self):
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "other", "description": "last month, recorded today",
            "amount": float(LAST_MONTH), "payment_method": "cash", "expense_date": LAST_MONTH_END.isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        db = self.session()
        try:
            admin = db.get(User, self.admin_id)
            pl = profit_loss(db, month_of(LAST_MONTH_END), None, admin)
            sheet = build_closing(db, LAST_MONTH_END, self.branch_id)["expenses"]
            entries = [e for e in ledger.journal(db, LAST_MONTH_END, LAST_MONTH_END) if e["source"] == "expenses"]
            today = build_closing(db, TODAY, self.branch_id)["expenses"]
        finally:
            db.close()
        # last month's sheet, last month's ledger and last month's P&L all carry the 70.00, on the same day
        self.assertEqual(Decimal(str(sheet["total"])), LAST_MONTH)
        self.assertEqual(len(entries), 1)
        self.assertEqual(sum((d for code, d, _c in entries[0]["lines"] if code == "6900"), Decimal("0")), LAST_MONTH)
        self.assertEqual(Decimal(str(pl["total_expenses"])), LAST_MONTH)
        # and today's sheet still does not count it, it names it
        self.assertEqual(Decimal(str(today["written_here_dated_elsewhere"]["total"])), BACKDATED + LAST_MONTH)

    def test_05_a_closed_month_still_refuses_a_backdated_expense(self):
        month = month_of(LAST_MONTH_END)
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": ""})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "other", "description": "into a closed month",
            "amount": 5.0, "payment_method": "cash", "expense_date": LAST_MONTH_END.isoformat()})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")


    def test_06_one_expense_two_halves_the_date_on_it_and_the_day_the_cash_moved(self):
        """The one scenario a pharmacist can read: where the expense is filed, and where the cash is counted.

        The expense is dated yesterday and written today. The sheet's expense rows and the ledger put it on yesterday,
        because that is the day the owner chose and the day the books read. The cash figures keep it on today, because
        that is the day the money left the drawer. The sheet states the difference in one line rather than hiding it.
        """
        db = self.session()
        try:
            exp = db.get(Expense, self.expense_id)
            written_day = exp.created_at.date()
            sheet_today = build_closing(db, TODAY, self.branch_id)
            sheet_yesterday = build_closing(db, YESTERDAY, self.branch_id)
            ledger_today = [e for e in ledger.journal(db, TODAY, TODAY) if e["source"] == "expenses"]
            ledger_yesterday = [e for e in ledger.journal(db, YESTERDAY, YESTERDAY) if e["source"] == "expenses"]
            figures = shift_figures(db, db.get(Shift, self.shift_id))
        finally:
            db.close()

        # the two halves name different days on purpose, and the difference is the point of the test
        self.assertEqual(written_day, TODAY)

        # filed on the date the owner put on it, in the sheet and in the books alike
        self.assertEqual(sheet_yesterday["expenses"]["basis"], "expense_date")
        self.assertEqual(Decimal(str(sheet_yesterday["expenses"]["total"])), BACKDATED)
        self.assertEqual(ledger_today, [])
        self.assertEqual(len(ledger_yesterday), 1)
        self.assertEqual(sum((d for code, d, _c in ledger_yesterday[0]["lines"] if code == "6900"), Decimal("0")),
                         BACKDATED)

        # counted on the day the money moved: the drawer is short by every cash expense written today, whatever date
        # each one carries, so the 100.00 dated yesterday still leaves today's till
        db = self.session()
        try:
            cash_written_today = sum((Decimal(str(e.amount)) for e in db.query(Expense).all()
                                      if e.created_at.date() == TODAY and e.payment_method == "cash"
                                      and e.category != "supplier_payment" and e.branch_id == self.branch_id),
                                     Decimal("0"))
        finally:
            db.close()
        self.assertGreaterEqual(cash_written_today, BACKDATED)
        self.assertEqual(Decimal(str(figures["expected_cash"])), Decimal("200") - cash_written_today)

        # and today's sheet says so on its face instead of dropping the row: what it names is exactly the expenses
        # written today whose date is another day, no more and no less
        db = self.session()
        try:
            written_elsewhere = [e for e in db.query(Expense).all()
                                 if e.created_at.date() == TODAY and e.expense_date != TODAY
                                 and e.category != "supplier_payment" and e.branch_id == self.branch_id]
        finally:
            db.close()
        expected = {"count": len(written_elsewhere),
                    "total": float(sum((Decimal(str(e.amount)) for e in written_elsewhere), Decimal("0"))),
                    "cash": float(sum((Decimal(str(e.amount)) for e in written_elsewhere if e.payment_method == "cash"),
                                      Decimal("0")))}
        self.assertGreaterEqual(expected["count"], 1)
        self.assertEqual(sheet_today["expenses"]["count"], 0)
        self.assertEqual(sheet_today["expenses"]["written_here_dated_elsewhere"], expected)
        line = next(r for r in closing_export_rows(sheet_today, ar=False) if "dated another day" in r[0])
        self.assertEqual(line[1], f"{expected['total']:.2f}")
        self.assertEqual(line[2], str(expected["count"]))


    def test_07_one_expense_two_figures_at_once_across_a_month_boundary(self):
        """The two halves in one place, across the month line, which is where they can disagree about the month.

        One expense written today and dated the last day of last month. Asserted together, not one at a time: last
        month's sheet files it, today's sheet does not count it and names it instead, and today's drawer and today's
        recorded cash both lose it because that is the day the money walked out.

        The row is inserted with a Core statement, not the ORM: since the closed-period guard (app/core/period_guard.py)
        the ORM flush refuses a row dated inside a closed month, which is the deliberate behaviour and test_05's job.
        This test is about what the sheets do with a row that is already in the books - a row written before the month
        was closed - so it builds that row the way the database holds it and leaves the refusal alone.
        """
        db = self.session()
        try:
            before_today = build_closing(db, TODAY, self.branch_id)
            before_figures = shift_figures(db, db.get(Shift, self.shift_id))
            before_last = build_closing(db, LAST_MONTH_END, self.branch_id)
        finally:
            db.close()

        amount = Decimal("40.00")
        db = self.session()
        try:
            db.execute(insert(Expense).values(
                branch_id=self.branch_id, category="other", description="month boundary, written today",
                amount=amount, payment_method="cash", expense_date=LAST_MONTH_END, created_at=clock.now()))
            db.commit()
            exp = (db.query(Expense).filter(Expense.description == "month boundary, written today")
                   .order_by(Expense.id.desc()).first())
            written_day = exp.created_at.date()
            after_today = build_closing(db, TODAY, self.branch_id)
            after_figures = shift_figures(db, db.get(Shift, self.shift_id))
            after_last = build_closing(db, LAST_MONTH_END, self.branch_id)
            db.execute(delete(Expense).where(Expense.id == exp.id))  # Core, for the same reason as the insert
            db.commit()
        finally:
            db.close()

        # filed where the owner put it: last month's sheet gains it
        self.assertEqual(written_day, TODAY)
        self.assertEqual(Decimal(str(after_last["expenses"]["total"])),
                         Decimal(str(before_last["expenses"]["total"])) + amount)
        # today's sheet does not count it, and names it rather than dropping it
        self.assertEqual(after_today["expenses"]["count"], before_today["expenses"]["count"])
        self.assertEqual(Decimal(str(after_today["expenses"]["total"])),
                         Decimal(str(before_today["expenses"]["total"])))
        self.assertEqual(Decimal(str(after_today["expenses"]["written_here_dated_elsewhere"]["total"])),
                         Decimal(str(before_today["expenses"]["written_here_dated_elsewhere"]["total"])) + amount)
        # counted where the money moved: today's recorded cash and today's drawer both lose it
        self.assertEqual(Decimal(str(after_today["reconciliation"]["net_cash_recorded"])),
                         Decimal(str(before_today["reconciliation"]["net_cash_recorded"])) - amount)
        self.assertEqual(Decimal(str(after_figures["expected_cash"])),
                         Decimal(str(before_figures["expected_cash"])) - amount)
        # and the statutory cash line the day sheet also carries is untouched by any of it
        self.assertEqual(after_today["reconciliation"]["cash_statutory_settlements_outside_shifts"],
                         before_today["reconciliation"]["cash_statutory_settlements_outside_shifts"])


if __name__ == "__main__":
    unittest.main()
