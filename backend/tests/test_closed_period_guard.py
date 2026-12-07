"""One guard for every row that can move the ledger.

The journal is derived (app/modules/finance/ledger.py builds it from the source tables), so there is no single
function that writes an entry. The one place every write passes through is the ORM flush, so the guard lives
there (app/core/period_guard.py) and refuses any row dated inside a month the owner closed, whatever route wrote
it. This file proves:

* every table the journal reads is in the guard's map, and every date and money column of it is named there, so a
  column added tomorrow fails this file instead of slipping through;
* every money path in #2151's writer table is refused with 409 `period_closed` when its day falls in a closed
  month, and none of them writes a row, moves a party balance, or adds an entry to that month (counted before and
  after, not inferred from the answer);
* the same paths still work, on the same day, in a month that is open;
* every helper that issues a write is wired into one of the two path lists: a helper nothing calls is a claim of
  coverage that does not exist;
* an edit that changes a money column or a booking day is refused, an edit that changes neither passes;
* deleting a money row in a closed month is refused;
* voiding a drawer cash-out dated inside a closed month is refused by the shift lock before the period guard ever
  sees it: the drawer it came out of must still be open, and the open drawer is today's. Protection by ordering is
  pinned here, and this file does NOT prove the guard on that path - the guard cannot be reached while the shift
  check runs first. A known gap, written down rather than claimed as coverage.

Isolated temporary SQLite database with the demo seed.
"""
import inspect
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
from app.core.period_guard import MONEY_ROWS, ClosedPeriodWrite  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AccountingPeriodClose, Branch, CashOutRequest, OpeningBalance, ClaimSettlement, CustomerPolicy, InsuranceCompany, SaleClaim,
    Customer, CustomerPayment, DeliveryRemittance, Driver,
    Expense, Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Sale, SaleItem, SaleReturn, Shift, ShiftHandover, StockMovement,
    Supplier,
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


# Helpers that only prepare the ground for a path: they write, but they are not a path themselves.
PREPARE_HELPERS = {"_sale_today", "_purchase_order_today", "_insured_sale_today"}
# Helpers with their own dedicated tests below, so they are covered without sitting in a path list.
DEDICATED_HELPERS = {"_drawer_expense"}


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

    # ---- the money paths -----------------------------------------------------------------------------------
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
        """Everything the paths need: a driver, an expiring batch, a second branch, and a person to hand a drawer to."""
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
            cls.batch_number = batch.batch_number
            cls.med_of_batch = batch.medicine_id
            cls.barcode = db.query(Medicine).filter(Medicine.id == batch.medicine_id).first().barcode
            other = db.query(Branch).filter(Branch.id != 1).first()
            cls.branch2 = other.id if other else 1
            handover_to = db.query(User).filter(User.username != "admin", User.is_active.is_(True)).first()
            cls.handover_to = handover_to.id if handover_to else None
            company = db.query(InsuranceCompany).first()
            if company is None:  # the demo seed has no insurer, and a settlement needs one that owes on a claim
                company = InsuranceCompany(name_en="guard insurer", name_ar="تأمين الحارس",
                                           default_coverage_pct=Decimal("50"))
                db.add(company)
                db.commit()
            cust = db.query(Customer).first()
            if company and cust:
                policy = db.query(CustomerPolicy).filter(CustomerPolicy.is_active.is_(True)).first()
                if policy is None:
                    policy = CustomerPolicy(customer_id=cust.id, company_id=company.id,
                                            coverage_pct=Decimal("50"), is_active=True)
                    db.add(policy)
                    db.commit()
                cls.insured_customer = policy.customer_id
                cls.policy_id = policy.id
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

    # ---- the rest of the money writers (#2151) ---------------------------------------------------------------
    def _sale_today(self, quantity: int) -> dict:
        """A sale taken today: it writes its own stock movement, so it is prepared before the row count is taken."""
        with at(self.real_day):
            sale = self.ok(self.c.post("/api/sales", headers=self.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                "items": [{"medicine_id": self.med, "quantity": quantity}]}))
        db = SessionLocal()
        try:
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).first().id
        finally:
            db.close()
        return {"sale_id": sale["id"], "item_id": item_id}

    def _whole_invoice_refund(self, ctx):
        return self.c.post(f"/api/sales/{ctx['sale_id']}/refund", headers=self.h, json={"reason": "guard"})

    def _return_against_the_invoice(self, ctx):
        return self.c.post(f"/api/sales/{ctx['sale_id']}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": ctx["item_id"], "quantity": 1}], "reason": "guard"})

    def _purchase_order_today(self) -> dict:
        """The order is placed today; only the receipt follows the test clock."""
        with at(self.real_day):
            order = self.ok(self.c.post("/api/purchases", headers=self.h, json={
                "supplier_id": self.supplier_id, "branch_id": 1,
                "items": [{"medicine_id": self.med, "quantity_ordered": 1, "unit_cost": 10}]}))
        db = SessionLocal()
        try:
            item_id = db.query(PurchaseOrderItem).filter(PurchaseOrderItem.purchase_order_id == order["id"]).first().id
        finally:
            db.close()
        return {"order_id": order["id"], "item_id": item_id}

    def _purchase_received(self, ctx):
        return self.c.post(f"/api/purchases/{ctx['order_id']}/receive", headers=self.h,
                           json={"items": [{"item_id": ctx["item_id"], "quantity_received": 1,
                                            "batch_number": "GUARD-1",
                                            "expiry_date": (clock.today() + timedelta(days=365)).isoformat()}]})

    def _stock_count_applied(self, ctx):
        """Open a count, scan the batch in, then apply: the apply writes the movements the guard watches."""
        count = self.ok(self.c.post("/api/inventory/counts", headers=self.h, json={"branch_id": 1, "note": "guard"}))
        self.ok(self.c.post(f"/api/inventory/counts/{count['id']}/scan", headers=self.h, json={
            "barcode": ctx["barcode"], "batch_number": ctx["batch_number"], "quantity": 1, "mode": "set"}))
        return self.c.post(f"/api/inventory/counts/{count['id']}/apply", headers=self.h, json={})

    def _inventory_adjustment(self, ctx):
        return self.c.post("/api/inventory/adjust", headers=self.h, json={
            "medicine_id": self.med_of_batch, "batch_id": self.batch_id, "branch_id": 1,
            "movement_type": "adjustment_out", "quantity": 1, "reason": "guard"})

    def _drawer_handover(self, ctx):
        return self.c.post(f"/api/shifts/{self.drawer}/handover", headers=self.h,
                           json={"to_user_id": ctx["to_user_id"], "counted_cash": 0})

    def _transfer_shipped(self, ctx):
        return self.c.post("/api/transfers/ship", headers=self.h, json={
            "from_branch_id": 1, "to_branch_id": self.branch2, "medicine_id": self.med, "quantity": 1})

    def _insured_sale_today(self) -> dict:
        """A sale on the insured customer leaves the company owing on a claim, and a settlement can only collect what
        is owed: the claim is the fixture."""
        with at(self.real_day):
            self.ok(self.c.post("/api/sales", headers=self.h, json={
                "branch_id": 1, "customer_id": self.insured_customer, "payment_method": "cash",
                "insurance_policy_id": self.policy_id, "amount_paid": 1000,
                "items": [{"medicine_id": self.med, "quantity": 1}]}))
        db = SessionLocal()
        try:
            claim = db.query(SaleClaim).order_by(SaleClaim.id.desc()).first()
            return {"company_id": claim.company_id if claim else None}
        finally:
            db.close()

    def _insurance_settlement(self, ctx):
        return self.c.post(f"/api/insurance/companies/{ctx['company_id']}/settlements", headers=self.h,
                           json={"amount": 1, "method": "bank", "note": "guard"})

    def extra_paths(self):
        """The money writers #2151 lists beyond the five above: each books a row the journal reads.

        (name, model the path writes, prepare the prerequisites, the call itself)."""
        return [
            ("a whole-invoice refund", StockMovement, lambda: self._sale_today(1), self._whole_invoice_refund),
            ("a return against the invoice", SaleReturn, lambda: self._sale_today(2), self._return_against_the_invoice),
            ("an inventory adjustment", StockMovement, lambda: {}, self._inventory_adjustment),
            ("a drawer handover", ShiftHandover, lambda: {"to_user_id": self.handover_to}, self._drawer_handover),
            ("a stock transfer shipped", StockMovement, lambda: {}, self._transfer_shipped),
            ("a purchase order received", StockMovement, self._purchase_order_today, self._purchase_received),
            ("an insurance settlement", ClaimSettlement, self._insured_sale_today, self._insurance_settlement),
            ("a stock count applied", StockMovement,
             lambda: {"barcode": self.barcode, "batch_number": self.batch_number}, self._stock_count_applied),
        ]

    def test_the_rest_of_the_money_paths_are_refused_in_a_closed_month(self):
        self._fixtures()
        for name, model, prepare, call in self.extra_paths():
            with self.subTest(path=name):
                ctx = prepare()
                before_rows = self.rows(model)
                before_entries = self.entries(self.month)
                with at(self.closed_day):
                    response = call(ctx)
                self.assertEqual(409, response.status_code, f"{name} was allowed: {response.text}")
                self.assertEqual("period_closed", response.json().get("code"), response.text)
                self.assertEqual(before_rows, self.rows(model), f"{name} wrote a row")
                self.assertEqual(before_entries, self.entries(self.month), f"{name} added an entry to {self.month}")

    def test_every_write_helper_is_wired_into_a_path_list(self):
        """A helper nothing calls is coverage that does not exist. Add it to a path list or delete it."""
        wired = {call.__name__ for _n, _m, call in self.paths()}
        wired |= {call.__name__ for _n, _m, _p, call in self.extra_paths()}
        wired |= PREPARE_HELPERS | DEDICATED_HELPERS
        dead = set()
        for name, fn in inspect.getmembers(self, inspect.ismethod):
            if not name.startswith("_") or name.startswith("__"):
                continue
            source = inspect.getsource(fn)
            if any(f".{verb}(" in source for verb in ("post", "put", "patch", "delete")):
                dead.add(name)
        self.assertEqual(set(), dead - wired, f"write helpers no path list calls: {sorted(dead - wired)}")

    def test_the_prepare_step_runs_before_the_row_count(self):
        """The refund's own sale writes a stock movement. If the prepare ran after the count, that movement would
        look like the refused refund writing a row: the refusal would pass for the wrong reason."""
        self._fixtures()
        for name, model, prepare, _call in self.extra_paths():
            before = self.rows(model)
            prepare()
            wrote = self.rows(model) - before
            if name == "a whole-invoice refund":
                self.assertEqual(1, wrote, "the sale's own stock movement is not in the baseline any more")

    # ---- the work the shop does today is never refused ----------------------------------------------------------
    def test_a_today_dated_adjustment_still_works_while_an_old_month_is_closed(self):
        """The shelf moves today. The guard refuses a date inside a closed month, never today's work: if this turns red
        the guard is stopping the shop and must not ship."""
        self._fixtures()
        before = self.rows(StockMovement)
        response = self._inventory_adjustment({})
        self.assertIn(response.status_code, (200, 201), response.text)
        self.assertGreater(self.rows(StockMovement), before, "the adjustment wrote no movement")

    def test_a_today_dated_stock_count_still_applies_while_an_old_month_is_closed(self):
        self._fixtures()
        before = self.rows(StockMovement)
        response = self._stock_count_applied({"barcode": self.barcode, "batch_number": self.batch_number})
        self.assertIn(response.status_code, (200, 201), response.text)
        self.assertGreater(self.rows(StockMovement), before, "applying the count wrote no movement")

    def test_a_today_dated_receipt_still_works_while_an_old_month_is_closed(self):
        self._fixtures()
        before = self.rows(StockMovement)
        response = self._purchase_received(self._purchase_order_today())
        self.assertIn(response.status_code, (200, 201), response.text)
        self.assertGreater(self.rows(StockMovement), before, "the receipt wrote no movement")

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

    def test_voiding_a_cash_out_dated_in_a_closed_month_is_refused_by_the_shift_lock(self):
        """Protection by ordering, not by the guard: the drawer check runs first and the guard is never reached, so this
        test proves the ordering only. Removing the shift check would leave this path unproven - the gap is known."""
        void_day = date(self.closed_day.year - 3, self.closed_day.month, 20)  # a month of its own: no other test closes it
        db = SessionLocal()
        try:
            row = Expense(branch_id=1, category="maintenance", amount=3, description="void me",
                          expense_date=void_day, payment_method="cash", shift_id=self.drawer,
                          created_at=datetime.combine(void_day, datetime.min.time()))
            db.add(row)
            db.commit()
            row_id = row.id
            admin = db.query(User).filter(User.username == "admin").first()
            close_month(db, admin, f"{void_day.year:04d}-{void_day.month:02d}", "closed after the row was written")
        finally:
            db.close()
        response = self.c.delete(f"/api/shifts/{self.drawer}/cash-out/{row_id}", headers=self.h)
        self.assertEqual(400, response.status_code, response.text)
        self.assertEqual("cash_out_not_in_shift", response.json().get("code"), response.text)

    def test_a_write_in_the_same_session_that_closed_the_month_is_refused(self):
        """The close row is still pending in the flush that closes the month, so the months must not be cached then.

        Before this, closing and writing in one session slipped through: the flush carrying the close cached the months
        the query could see, which did not include the month it was closing, and the next write in that session read
        the stale set (measured: cache after close = set(), the write passed; a fresh session refused it).
        """
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            close_month(db, admin, "2018-05", "closed and written in one session")
            db.commit()
            with self.assertRaises(ClosedPeriodWrite) as caught:
                db.add(OpeningBalance(version=1, account="1000", as_of=date(2018, 5, 1), amount=500,
                                      created_by=admin.id))
                db.commit()
            db.rollback()
            written = db.query(OpeningBalance).filter(OpeningBalance.as_of == date(2018, 5, 1)).count()
        finally:
            db.close()
        self.assertIn("2018-05", str(caught.exception))
        self.assertEqual(0, written, "a write in the closing session reached the closed month")


if __name__ == "__main__":
    unittest.main()
