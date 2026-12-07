"""Verified rule: the only two money payloads that carry a date are guarded, and no other date can be smuggled in.

`ExpenseCreate.expense_date` and the openings' `as_of` are the only client-supplied dates that reach the ledger. Both are
refused inside a closed month. Every other money payload has no date field at all, so the write date is always "today" from
the same clock `close_month` compares against - which is why the eight unguarded paths are latent rather than live.

These tests pin that reasoning so it cannot rot silently:
  1. an expense dated inside a closed month is refused and records nothing;
  2. the same expense dated today is accepted (the refusal is about the date, not about expenses being blocked);
  3. unknown date keys in a money body are dropped - a supplier payment cannot be backdated by sending `paid_at`;
  4. a date in the query string is ignored - the expense is booked today, not on the date in the URL.

If any of 3 or 4 starts failing, a date has become reachable on a path that has no guard, and #2064 is live.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_dates_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'd.db').as_posix()}"
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "verified-client")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "verified-secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "verified-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import move_calendar  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

DECEMBER = date(2026, 12, 7)
NOVEMBER_DAY = "2026-11-20"
TODAY = "2026-12-07"


class VerifiedClosedMonthDates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        move_calendar(date(2026, 11, 10))
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        before = {key: os.environ.get(key) for key in ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD")}
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "admin12345"
        try:
            with SessionLocal() as db:
                seed_database(db)
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
        self.assertEqual(login.status_code, 200, f"the owner login failed: {login.status_code} {login.text}")
        self.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        status, opened = self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})
        self.assertEqual(status, 200, f"opening the shift failed: {status} {opened}")
        self.shift = opened["id"]
        status, supplier = self.call("POST", "/api/suppliers", {
            "name_en": "VERIFIED Date Supplier", "name_ar": "مورد", "phone": "01000000066"})
        self.assertEqual(status, 200, f"creating the supplier failed: {status} {supplier}")
        self.supplier = supplier["id"]

    def call(self, method, path, body=None):
        r = self.client.request(method, path, json=body, headers=self.h)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def close_november(self):
        status, current = self.call("GET", "/api/shifts/current")
        self.assertEqual(status, 200, f"reading the open shift failed: {status} {current}")
        figures = current.get("figures") or (current.get("shift") or {}).get("figures") or {}
        status, closed_shift = self.call("POST", f"/api/shifts/{self.shift}/close",
                                         {"counted_cash": figures.get("expected_cash")})
        self.assertEqual(status, 200, f"closing the drawer failed: {status} {closed_shift}")
        move_calendar(DECEMBER)
        status, locked = self.call("POST", "/api/payroll/lock", {"month": "2026-11"})
        self.assertEqual(status, 200, f"locking November's payroll failed: {status} {locked}")
        status, closed = self.call("POST", "/api/ledger/periods/2026-11/close", {"note": "verified"})
        self.assertEqual(status, 200, f"closing November failed: {status} {closed}")
        status, opened = self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})
        self.assertEqual(status, 200, f"opening December's drawer failed: {status} {opened}")
        self.december_shift = opened["id"]

    def november_ledger(self):
        status, data = self.call("GET", "/api/ledger/trial-balance?date_from=2026-11-01&date_to=2026-11-30")
        self.assertEqual(status, 200, f"reading November's trial balance failed: {status} {data}")
        return round(float(data.get("total_debit") or 0), 2), round(float(data.get("total_credit") or 0), 2), data.get("accounts") or []

    def expense(self, expense_date, description="كهرباء"):
        body = {"branch_id": 1, "category": "utilities", "description": description, "amount": 250.0,
                "payment_method": "bank_transfer"}
        if expense_date is not None:
            body["expense_date"] = expense_date
        return self.call("POST", "/api/finance/expenses", body)

    # ---------------------------------------------------------------- the rules
    def test_an_expense_dated_inside_a_closed_month_is_refused_and_records_nothing(self):
        self.close_november()
        before = self.november_ledger()
        status, refused = self.expense(NOVEMBER_DAY, "كهرباء نوفمبر")
        self.assertEqual(status, 409, f"an expense dated {NOVEMBER_DAY} inside a closed November answered {status} {refused}")
        self.assertEqual(refused.get("code"), "period_closed",
                         f"the refusal answered {refused.get('code')}, expected period_closed")
        after = self.november_ledger()
        self.assertEqual(before, after, f"the refused expense still moved November: {before} -> {after}")
        self.assertEqual(after[0], 0.0, f"November's total debit should still be 0.00, got {after[0]}")

    def test_the_same_expense_dated_today_is_accepted(self):
        self.close_november()
        before = self.november_ledger()
        status, created = self.expense(TODAY, "كهرباء ديسمبر")
        self.assertEqual(status, 200, f"an expense dated today ({TODAY}) was refused: {status} {created}")
        self.assertEqual(self.november_ledger(), before,
                         "an expense dated today changed November's ledger, so its date did not come from the payload alone")

    def test_unknown_date_keys_in_a_money_body_are_dropped(self):
        self.close_november()
        status, posted = self.call("POST", "/api/ledger/opening-balances/parties", {
            "as_of": "2026-12-01", "customers": [], "suppliers": [{"id": self.supplier, "amount": 500}]})
        self.assertEqual(status, 200, f"giving the supplier a balance failed: {status} {posted}")
        before = self.november_ledger()
        status, paid = self.call("POST", "/api/suppliers/payments", {
            "supplier_id": self.supplier, "amount": 10.0, "method": "cash",
            "paid_at": NOVEMBER_DAY, "created_at": NOVEMBER_DAY, "date": NOVEMBER_DAY, "payment_date": NOVEMBER_DAY})
        self.assertEqual(status, 200, f"the payment itself failed: {status} {paid}")
        status, listing = self.call("GET", f"/api/suppliers/{self.supplier}/payments")
        self.assertEqual(status, 200, f"reading the payments failed: {status} {listing}")
        rows = listing if isinstance(listing, list) else (listing.get("payments") or [])
        self.assertTrue(rows, f"the payment was not recorded: {listing}")
        paid_at = str(rows[0].get("paid_at") or "")
        self.assertTrue(paid_at.startswith(TODAY),
                        f"a date sent in the body was accepted: paid_at is {paid_at}, expected {TODAY}")
        self.assertEqual(self.november_ledger(), before,
                         "a payment carrying date keys in the body moved November's closed ledger")

    def test_a_date_in_the_query_string_is_ignored(self):
        self.close_november()
        before = self.november_ledger()
        status, created = self.call("POST", f"/api/finance/expenses?expense_date={NOVEMBER_DAY}&date={NOVEMBER_DAY}",
                                    {"branch_id": 1, "category": "utilities", "description": "كهرباء بالكويري",
                                     "amount": 250.0, "payment_method": "bank_transfer"})
        self.assertEqual(status, 200, f"an expense with no body date was refused: {status} {created}")
        self.assertEqual(self.november_ledger(), before,
                         f"a date in the query string reached the ledger and moved closed November: {self.november_ledger()}")


if __name__ == "__main__":
    unittest.main()
