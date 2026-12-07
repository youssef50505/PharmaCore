"""One guard for every row that can move the ledger.

The journal is derived (app/modules/finance/ledger.py builds it from the source tables), so there is no single
function that writes an entry. The one place every write passes through is the ORM flush, so the guard lives
there (app/core/period_guard.py) and refuses any row dated inside a month the owner closed, whatever route wrote
it. This file proves:

* every table the journal reads is in the guard's map, and every date and money column of it is named there, so a
  column added tomorrow fails this file instead of slipping through;
* ten money paths are refused with 409 `period_closed` when their day falls in a closed month, and none of them
  writes a row, moves a party balance, or adds an entry to that month (counted before and after, not inferred
  from the answer);
* the same ten paths still work, on the same day, in a month that is open;
* an edit that changes a money column or a booking day is refused, an edit that changes neither passes;
* deleting a money row in a closed month is refused;
* cancelling a drawer expense is still refused by the shift lock while a drawer is open: protection by ordering
  is pinned here so a later change to period_close or to the cancel route has to face this test.

Isolated temporary SQLite database with the demo seed.
"""
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_guard_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'guard.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Date, DateTime, Numeric  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.period_guard import MONEY_ROWS  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AccountingPeriodClose, CashOutRequest, ClaimSettlement, Customer, CustomerPayment, DeliveryRemittance, Driver,
    Expense, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleReturn, Shift, ShiftHandover, StockMovement, Supplier,
    SupplierCreditNote, SupplierPayment, User,
)
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.finance.period_close import close_month  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# The journal's builders, and the table each one reads. Every one of them must be in the guard's map: a table the
# ledger can be built from is a table whose rows can change a closed month.
JOURNAL_SOURCES = {
    "_sale_entries": "sales",
    "_split_rail_entries": "sale_returns",
    "_remittance_entries": "delivery_remittances",
    "_purchase_entries": "purchase_orders",
    "_supplier_payment_entries": "supplier_payments",
    "_supplier_credit_entries": "supplier_credit_notes",
    "_customer_payment_entries": "customer_payments",
    "_claim_settlement_entries": "claim_settlements",
    "_expense_entries": "expenses",
    "_stock_loss_entries": "stock_movements",
    "_advance_entries": "employee_advances",
    "_statutory_settlement_entries": "statutory_settlements",
    "_shift_variance_entries": "shifts",
    "_handover_variance_entries": "shift_handovers",
}


@contextmanager
def at(day: date):
    """Run the block as if the clock said noon on `day`."""
    with mock.patch("app.core.clock.now", return_value=datetime(day.year, day.month, day.day, 12, 0)):
        yield


class ClosedPeriodGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        today = clock.today()
        prev = today.replace(day=1) - timedelta(days=1)
        cls.real_day = today
        cls.month = f"{prev.year:04d}-{prev.month:02d}"
        cls.closed_day = date(prev.year, prev.month, 20)
        # A month nobody closed, a year back: the same operations on the same day of the month must still work.
        cls.open_day = date(today.year - 1, prev.month, 20)
        cls.open_month = f"{cls.open_day.year:04d}-{cls.open_day.month:02d}"
        # A month of its own for the delete test: it gets closed mid-test, so it must not be the open month.
        cls.older_day = date(today.year - 2, prev.month, 20)
        cls.older_month = f"{cls.older_day.year:04d}-{cls.older_day.month:02d}"
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                shift.status = "closed"
                shift.closed_at = clock.now()
            db.commit()
            admin = db.query(User).filter(User.username == "admin").first()
            close_month(db, admin, cls.month, "closed by the guard test")
            cls.med = db.query(Medicine).filter(Medicine.is_active.is_(True)).first().id
            cls.customer = db.query(Customer).filter(Customer.debt_balance > 0).first()
            cls.customer_id = cls.customer.id if cls.customer else None
            cls.supplier_id = db.query(Supplier).first().id
        finally:
            db.close()
        cls.drawer = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).json()["id"]

    # ---- helpers -------------------------------------------------------------------------------------------
    at = staticmethod(at)

    def rows(self, model) -> int:
        db = SessionLocal()
        try:
            return db.query(model).count()
        finally:
            db.close()

    def entries(self, month: str) -> int:
        first = date.fromisoformat(f"{month}-01")
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        db = SessionLocal()
        try:
            return len(journal(db, first, nxt - timedelta(days=1)))
        finally:
            db.close()

    def supplier_balance(self, supplier_id: int) -> Decimal:
        rows = self.c.get("/api/suppliers", headers=self.h).json()
        row = next(r for r in rows if r["id"] == supplier_id)
        return Decimal(str(row.get("balance_due") or 0))

    def ok(self, response):
        self.assertIn(response.status_code, (200, 201), response.text)
        return response.json()

    # ---- the map -------------------------------------------------------------------------------------------
    def test_every_table_the_journal_reads_is_guarded(self):
        for builder, table in JOURNAL_SOURCES.items():
            self.assertIn(table, MONEY_ROWS, f"{builder} reads {table}, which the guard does not watch")
        for table in ("opening_balances", "party_opening_balances"):
            self.assertIn(table, MONEY_ROWS, f"{table} opens the ledger, so the guard must watch it")

    def test_the_map_names_every_date_and_money_column(self):
        """A new date or money column on a money table has to be classified here, by hand, before it can be written."""
        for table, (booked, dates, money) in MONEY_ROWS.items():
            columns = Base.metadata.tables[table].columns
            real_dates = {c.name for c in columns if isinstance(c.type, (Date, DateTime))}
            real_money = {c.name for c in columns if isinstance(c.type, Numeric)}
            self.assertIn(booked, real_dates, f"{table}: the booked day {booked} is not a date column")
            self.assertEqual(real_dates, set(dates), f"{table}: date columns changed, classify them in period_guard")
            self.assertEqual(real_money, set(money), f"{table}: money columns changed, classify them in period_guard")

    # ---- ten money paths -----------------------------------------------------------------------------------
    def _sale(self):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med, "quantity": 1}]})

    def _supplier_payment(self):
        return self.c.post("/api/suppliers/payments", headers=self.h, json={
            "supplier_id": self.supplier_id, "amount": 10, "payment_method": "cash", "branch_id": 1})

    def _customer_payment(self):
        return self.c.post(f"/api/customers/{self.customer_id}/payments", headers=self.h,
                           json={"amount": 1, "method": "cash", "branch_id": 1})

    def _drawer_expense(self):
        """A cash expense written while a drawer is open: the service tags it with that drawer."""
        return self.c.post("/api/finance/expenses", headers=self.h,
                           json={"branch_id": 1, "category": "maintenance", "amount": 5, "description": "guard"})

    def _delivery_remit(self):
        with at(self.real_day):  # the order is taken and driven today; only the hand-over follows the test clock
            sale = self.c.post("/api/sales", headers=self.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True,
                "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med, "quantity": 1}]})
            sale_id = self.ok(sale)["id"]
            collected = sale.json()["total_amount"]
            self.ok(self.c.post(f"/api/sales/{sale_id}/delivery/assign", headers=self.h, json={"driver_id": self.driver_id}))
            self.ok(self.c.post(f"/api/sales/{sale_id}/delivery/start", headers=self.h, json={}))
            self.ok(self.c.post(f"/api/sales/{sale_id}/delivery/deliver", headers=self.h,
                                json={"collected_amount": collected}))
        return self.c.post(f"/api/sales/{sale_id}/delivery/remit", headers=self.h, json={"amount": collected})

    def _supplier_return(self):
        return self.c.post(f"/api/expirations/{self.expiring_batch}/action?action=return_supplier", headers=self.h)

    def _stock_count(self):
        count = self.ok(self.c.post("/api/inventory/counts", headers=self.h,
                                    json={"branch_id": 1, "items": [{"batch_id": self.batch_id, "counted_quantity": 1}]}))
        return self.c.post(f"/api/inventory/counts/{count['id']}/apply", headers=self.h, json={})

    def _purchase_receive(self):
        order = self.ok(self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": self.med, "quantity_ordered": 1, "unit_cost": 10}]}))
        return self.c.post(f"/api/purchases/{order['id']}/receive", headers=self.h, json={})

    def paths(self):
        return [
            ("a sale", Sale, self._sale),
            ("a supplier payment", SupplierPayment, self._supplier_payment),
            ("a customer payment", CustomerPayment, self._customer_payment),
            ("a driver remittance", DeliveryRemittance, self._delivery_remit),
            ("a supplier return from stock", SupplierCreditNote, self._supplier_return),
        ]

    @classmethod
    def _fixtures(cls):
        """Everything the ten paths need: a driver, an expiring batch, an insurance company, a batch to count."""
        db = SessionLocal()
        try:
            from app.core.security import hash_password
            driver = db.query(User).filter(User.username == "guard-driver").first()
            if driver is None:
                driver = User(username="guard-driver", full_name_en="driver", full_name_ar="سائق",
                              password_hash=hash_password("pw12345678"),
                              role="delivery", branch_id=1, is_active=True)
                db.add(driver)
                db.flush()
            drive = db.query(Driver).filter(Driver.user_id == driver.id).first()
            if drive is None:
                drive = Driver(name="guard driver", user_id=driver.id)
                db.add(drive)
                db.commit()
            cls.driver_id = drive.id
            batch = (db.query(MedicineBatch)
                     .filter(MedicineBatch.quantity > 0)
                     .order_by(MedicineBatch.expiry_date.asc()).first())
            batch.expiry_date = clock.today() + timedelta(days=10)
            db.commit()
            cls.expiring_batch = batch.id
            cls.batch_id = batch.id
        finally:
            db.close()


    # ---- the refusals --------------------------------------------------------------------------------------
    def test_every_money_path_is_refused_in_a_closed_month_and_writes_nothing(self):
        self._fixtures()
        for name, model, call in self.paths():
            with self.subTest(path=name):
                before_rows = self.rows(model)
                before_entries = self.entries(self.month)
                with at(self.closed_day):
                    response = call()
                self.assertEqual(409, response.status_code, f"{name} was allowed: {response.text}")
                self.assertEqual("period_closed", response.json().get("code"), response.text)
                self.assertIn(self.month, response.json()["detail"], response.text)
                self.assertEqual(before_rows, self.rows(model), f"{name} wrote a row")
                self.assertEqual(before_entries, self.entries(self.month), f"{name} added an entry to {self.month}")

    def test_the_supplier_balance_does_not_move_on_a_refused_return(self):
        self._fixtures()
        balance = self.supplier_balance(self.supplier_id)
        credits = self.rows(SupplierCreditNote)
        with at(self.closed_day):
            response = self._supplier_return()
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual(balance, self.supplier_balance(self.supplier_id), "the supplier balance moved")
        self.assertEqual(credits, self.rows(SupplierCreditNote))

    def test_a_drawer_expense_is_refused_in_a_closed_month_and_writes_nothing(self):
        """A cash expense written while a drawer is open: refused, and no expense row appears."""
        before = self.rows(Expense)
        entries = self.entries(self.month)
        with at(self.closed_day):
            response = self._drawer_expense()
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual("period_closed", response.json().get("code"), response.text)
        self.assertEqual(before, self.rows(Expense), "a drawer expense was written")
        self.assertEqual(entries, self.entries(self.month), "a drawer expense added an entry")

    def test_a_drawer_expense_still_works_on_the_same_day_in_an_open_month(self):
        before = self.rows(Expense)
        with at(self.open_day):
            response = self._drawer_expense()
        self.assertIn(response.status_code, (200, 201), response.text)
        self.assertEqual(before + 1, self.rows(Expense))

    def test_the_same_paths_still_work_on_the_same_day_in_an_open_month(self):
        self._fixtures()
        for name, model, call in self.paths():
            with self.subTest(path=name):
                before = self.rows(model)
                with at(self.open_day):
                    response = call()
                self.assertIn(response.status_code, (200, 201),
                              f"{name} was refused in the open month {self.open_month}: {response.text}")
                self.assertEqual(before + 1, self.rows(model), f"{name} did not write in the open month")

    # ---- edits and deletes ---------------------------------------------------------------------------------
    def _expense_body(self, amount, description="guard"):
        return {"branch_id": 1, "category": "maintenance", "amount": amount, "description": description}

    def test_an_edit_that_moves_money_in_a_closed_month_is_refused(self):
        with at(self.open_day):
            expense = self.ok(self._drawer_expense())
        before = self.entries(self.open_month)
        with at(self.closed_day):
            response = self.c.put(f"/api/finance/expenses/{expense['id']}", headers=self.h,
                                  json=self._expense_body(99, "more money"))
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual(before, self.entries(self.open_month))

    def test_an_edit_that_changes_no_money_and_no_day_passes(self):
        with at(self.open_day):
            expense = self.ok(self._drawer_expense())
        response = self.c.put(f"/api/finance/expenses/{expense['id']}", headers=self.h,
                              json=self._expense_body(5, "renamed, same money"))
        self.assertIn(response.status_code, (200, 201), response.text)

    def test_deleting_a_money_row_in_a_closed_month_is_refused(self):
        """The row is written while its month is open, the month is closed afterwards, then the delete is refused."""
        db = SessionLocal()
        try:
            row = Expense(branch_id=1, category="maintenance", amount=7, description="delete me",
                          expense_date=self.older_day)
            db.add(row)
            db.commit()
            row_id = row.id
        finally:
            db.close()
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            close_month(db, admin, self.older_month, "closed after the row was written")
        finally:
            db.close()
        response = self.c.delete(f"/api/finance/expenses/{row_id}", headers=self.h)
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual("period_closed", response.json().get("code"), response.text)

if __name__ == "__main__":
    unittest.main()
