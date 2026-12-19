"""Finance: summary and expenses (rules and queries; HTTP routes are in `api/finance_api.py`)."""
from datetime import date, datetime, timedelta
from typing import Optional
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.modules.pos.shift_lifecycle import open_drawer_or_none, user_holds_drawer
from app.modules.finance.period_close import assert_expense_day_open
from app.modules.finance.payroll_paid import (employer_insurance_parts, employer_insurance_total, paid_payroll,
                                                  withheld_parts, withheld_total)
from app.modules.pos.shift_read_model import cash_out_threshold as _cash_out_threshold
from app.core import clock
from app.modules.finance.accounting import sale_effects, totals as acct_totals
from app.modules.finance import ledger as finance_ledger
from app.core.i18n import PURCHASE_NEEDS_RECEIPT
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.shared.dedupe import pg_serialize, window_start
from app.models import (
    Branch,
    CashOutRequest,
    ClaimSettlement,
    Customer,
    CustomerPayment,
    DeliveryRemittance,
    Expense,
    PurchaseOrder,
    Shift,
    Supplier,
    SupplierPayment,
    User,
)
from app.core.permissions import is_owner
from app.modules.analytics.report_export import report_period
from app.schemas import ExpenseCreate
from app.core.security import in_own_branch, log_audit, log_denied
from app.shared.services import D, money_float, money_for_column, money_round

# "purchase" is not here on purpose: buying stock is recorded by receiving its purchase order, which creates the batch
# and moves the inventory. An expense row for it counted the goods as a cost and left the shelf empty.
EXPENSE_CATEGORIES = {"rent", "utilities", "salaries", "maintenance", "marketing", "other", "backup"}
# "bank" is a payment straight from the bank account: the expense is booked against 1010 and the drawer is never
# touched, so the shift's expected cash and the cash reconciliation stay about cash only.
EXPENSE_PAYMENT_METHODS = {"cash", "bank", "bank_transfer", "instapay", "card", "wallet"}


def _cash_received(db: Session, effects: list, since: datetime, until: datetime, branch_id: Optional[int]) -> Decimal:
    """Money that actually came in (cash and bank), the same split the ledger journal uses: an invoice brings in its
    total minus the customer's debt, the insurer's share and what the driver still holds at the door; refunds give
    back the same part. Driver remittances, customer debt payments and company settlements are money in too."""
    zero = Decimal("0")
    total = zero
    for r in effects:
        paid = r["total"] - D(r.get("debt") or 0) - D(r.get("insured") or 0)
        if r["sign"] > 0:
            total += paid - D(r.get("door") or 0)
        else:
            total -= paid - D(r.get("door_out") or 0)
    rem = db.query(func.coalesce(func.sum(DeliveryRemittance.amount), 0.0)).filter(DeliveryRemittance.created_at >= since, DeliveryRemittance.created_at < until)
    pay = db.query(func.coalesce(func.sum(CustomerPayment.amount), 0.0)).filter(CustomerPayment.created_at >= since, CustomerPayment.created_at < until)
    if branch_id:
        rem = rem.filter(DeliveryRemittance.branch_id == branch_id)
        pay = pay.filter(CustomerPayment.branch_id == branch_id)
    total += D(str(rem.scalar() or 0)) + D(str(pay.scalar() or 0))
    # a settlement names a branch only when the cash went into that branch's drawer (the ledger's rule), so a branch
    # view counts those and leaves out a transfer, a cheque or cash that went to the safe
    stl = db.query(func.coalesce(func.sum(ClaimSettlement.amount), 0.0)).filter(
        ClaimSettlement.created_at >= since, ClaimSettlement.created_at < until)
    if branch_id:
        stl = stl.filter(ClaimSettlement.branch_id == branch_id)
    total += D(str(stl.scalar() or 0))
    return total


def _period_expenses(db: Session, branch_id: Optional[int], start: date, end: date, since: datetime, until: datetime):
    """The period's expenses (three columns, no ORM entity per row: a year of expenses can be tens of thousands),
    its newest 100 with their branch for the page, and the supplier-payment query branch-scoped the same way."""
    exp_q = db.query(Expense).filter(Expense.expense_date >= start, Expense.expense_date <= end, Expense.category != "supplier_payment")
    pay_q = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= since, SupplierPayment.paid_at < until)
    if branch_id:
        exp_q = exp_q.filter(Expense.branch_id == branch_id)
        # a payment belongs to the branch whose drawer or bank paid it (the ledger's rule). The old inner join on the
        # purchase order dropped every on-account payment (no PO) from a branch view; a legacy row with no branch of
        # its own still falls back to its purchase order's branch
        pay_q = pay_q.outerjoin(PurchaseOrder, SupplierPayment.purchase_order_id == PurchaseOrder.id).filter(
            or_(SupplierPayment.branch_id == branch_id,
                (SupplierPayment.branch_id.is_(None)) & (PurchaseOrder.branch_id == branch_id))
        )
    expenses = exp_q.with_entities(Expense.category, Expense.branch_id, Expense.amount).all()
    newest = exp_q.options(joinedload(Expense.branch)).order_by(Expense.expense_date.desc(), Expense.id.desc()).limit(100).all()
    return expenses, newest, pay_q


def _payroll_figures(db: Session, start: date, end: date, branch_id: Optional[int], salaries_recorded: Decimal):
    """Monthly commitment, the period's pro-rata estimate and the part that no payroll run or expense covers yet.
    Months a payroll run already paid are settled: drop the base-salary estimate of the paid employees for the days
    they cover, and do not let the run's (hours based) expense cover the estimate of employees still unpaid."""
    users_q = db.query(User).filter(User.is_active == True, or_(User.hire_date.is_(None), User.hire_date <= end))  # noqa: E712  (not hired yet: no payroll in the period)
    if branch_id:
        users_q = users_q.filter(User.branch_id == branch_id)
    payroll_monthly = sum((D(u[0] or 0) for u in users_q.with_entities(User.salary).all()), Decimal("0"))
    period_days = (end - start).days + 1
    payroll_estimate = (payroll_monthly * Decimal(period_days) / Decimal("30")).quantize(Decimal("0.01"))
    paid_rows, run_salaries = paid_payroll(db, start, end, branch_id)
    for salary, mfirst, mlast in paid_rows:
        overlap = (min(end, mlast) - max(start, mfirst)).days + 1
        payroll_estimate -= (salary * Decimal(overlap) / Decimal("30")).quantize(Decimal("0.01"))
    payroll_estimate = max(payroll_estimate, Decimal("0"))
    payroll_unrecorded = max(payroll_estimate - max(salaries_recorded - run_salaries, Decimal("0")), Decimal("0"))
    return payroll_monthly, payroll_estimate, payroll_unrecorded


def _breakdowns(effects: list, expenses: list):
    """Payment-method, expense-category and per-branch totals built from the period's rows."""
    payment_breakdown: dict[str, Decimal] = {}
    for r in effects:
        payment_breakdown[r["payment_method"]] = payment_breakdown.get(r["payment_method"], Decimal("0")) + r["sign"] * r["total"]

    expense_breakdown: dict[str, Decimal] = {}
    for e in expenses:
        expense_breakdown[e.category] = expense_breakdown.get(e.category, Decimal("0")) + D(e.amount)

    by_branch: dict[int, dict] = {}
    for r in effects:
        row = by_branch.setdefault(r["branch_id"], {"revenue": Decimal("0"), "cogs": Decimal("0"), "expenses": Decimal("0")})
        row["revenue"] += r["sign"] * (r["total"] - r["tax"])
        row["cogs"] += r["sign"] * r["cost"]
    for e in expenses:
        row = by_branch.setdefault(e.branch_id, {"revenue": Decimal("0"), "cogs": Decimal("0"), "expenses": Decimal("0")})
        row["expenses"] += D(e.amount)
    return payment_breakdown, expense_breakdown, by_branch


def _branches_out(db: Session, by_branch: dict) -> list[dict]:
    """The per-branch rows, ordered by branch id."""
    branch_names = {b.id: b for b in db.query(Branch).filter(Branch.id.in_(list(by_branch.keys()) or [0])).all()}
    return [
        {
            "branch_id": bid,
            "name_en": branch_names[bid].name_en if bid in branch_names else "",
            "name_ar": branch_names[bid].name_ar if bid in branch_names else "",
            "revenue": money_float(r["revenue"]),
            "gross_profit": money_float(r["revenue"] - r["cogs"]),
            "expenses": money_float(r["expenses"]),
            "net_profit": money_float(r["revenue"] - r["cogs"] - r["expenses"]),
        }
        for bid, r in sorted(by_branch.items())
    ]


def finance_summary(db: Session, current_user: User, branch_id: Optional[int], days: int,
                    date_from: Optional[date], date_to: Optional[date]) -> dict:
    start, end = report_period(days, date_from, date_to)
    since = datetime.combine(start, datetime.min.time())
    until = datetime.combine(end + timedelta(days=1), datetime.min.time())
    expenses, newest, pay_q = _period_expenses(db, branch_id, start, end, since, until)
    effects = sale_effects(db, since, until, branch_id)  # revenue net of tax, refunds on the refund day (accounting.py)
    t = acct_totals(effects)

    revenue = t["revenue"]
    tax_collected = t["tax"]
    cogs = t["cogs"]
    gross_profit = revenue - cogs
    operating_expenses = sum((D(e.amount) for e in expenses), Decimal("0"))
    salaries_recorded = sum((D(e.amount) for e in expenses if e.category == "salaries"), Decimal("0"))
    # A payroll run's expense row is the net it paid out; the whole gross is the salary expense, because what the
    # employee never received (his insurance, his income tax, the advance installment deducted from him) was spent on
    # his behalf and is owed or taken off his advance. The ledger books the same gross (finance/ledger.py).
    withheld_rows = withheld_parts(db, start, end, branch_id)
    withheld = withheld_total(withheld_rows)
    # the employer's own insurance share is a cost of the period with no cash movement, booked to 6150 by the ledger
    employer_rows = employer_insurance_parts(db, start, end, branch_id)
    employer = employer_insurance_total(employer_rows)
    payroll_accrued = operating_expenses + withheld + employer
    supplier_payments_out = sum((D(p[0]) for p in pay_q.with_entities(SupplierPayment.amount).all()), Decimal("0"))
    # Cash view: what actually came in (tax included, refunds paid back) and went out in the period.
    cash_in = _cash_received(db, effects, since, until, branch_id)
    cash_net = cash_in - operating_expenses - supplier_payments_out

    payroll_monthly, payroll_estimate, payroll_unrecorded = _payroll_figures(db, start, end, branch_id, salaries_recorded)
    # Accrual view: goods cost is already in COGS when sold, so supplier payments are NOT subtracted again.
    # Payroll: recorded salaries are in operating expenses; the part not yet recorded is deducted as a labelled estimate.
    net_before_estimate = gross_profit - payroll_accrued
    net_profit = net_before_estimate - payroll_unrecorded

    payment_breakdown, expense_breakdown, by_branch = _breakdowns(effects, expenses)
    # the same gross in the category and per-branch rows, so the parts add up to the total above
    expense_breakdown["salaries"] = expense_breakdown.get("salaries", Decimal("0")) + withheld
    if employer:
        expense_breakdown["employer_insurance"] = employer
    for part in withheld_rows.values():
        row = by_branch.setdefault(part["branch_id"], {"revenue": Decimal("0"), "cogs": Decimal("0"), "expenses": Decimal("0")})
        row["expenses"] += part["insurance"] + part["tax"] + part["advance"]
    for part in employer_rows.values():
        row = by_branch.setdefault(part["branch_id"], {"revenue": Decimal("0"), "cogs": Decimal("0"), "expenses": Decimal("0")})
        row["expenses"] += part["amount"]
    branches_out = _branches_out(db, by_branch)

    supplier_debts = D(db.query(func.coalesce(func.sum(Supplier.balance_due), 0.0)).scalar() or 0)
    customer_debts = D(db.query(func.coalesce(func.sum(Customer.debt_balance), 0.0)).scalar() or 0)

    return {
        "period_days": (end - start).days + 1,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "pnl": {
            "revenue": money_float(revenue),
            "cogs": money_float(cogs),
            "gross_profit": money_float(gross_profit),
            "gross_margin_pct": round(float(gross_profit / revenue * Decimal("100")), 1) if revenue > Decimal("0") else 0.0,
            "operating_expenses": money_float(payroll_accrued),
            "salaries_recorded": money_float(salaries_recorded + withheld),
            "supplier_payments_out": money_float(supplier_payments_out),
            "net_profit": money_float(net_profit),
            "net_margin_pct": round(float(net_profit / revenue * Decimal("100")), 1) if revenue > Decimal("0") else 0.0,
            "payroll_estimate_for_period": money_float(payroll_estimate),
            "payroll_not_recorded": money_float(payroll_unrecorded),
            "net_profit_after_unrecorded_payroll": money_float(net_profit),
            "net_profit_before_estimated_payroll": money_float(net_before_estimate),
            "payroll_estimated": payroll_unrecorded > 0,
            "tax_collected": money_float(tax_collected),
            "refunds_total": money_float(t["refund_total"] - t["refund_tax"]),
            "cash_net": money_float(cash_net),
            "supplier_debts": money_float(supplier_debts),
            "customer_debts": money_float(customer_debts),
            "monthly_payroll_commitment": money_float(payroll_monthly),
        },
        "branches": branches_out,
        "payment_methods": [{"method": k, "amount": money_float(v)} for k, v in payment_breakdown.items()],
        "expense_categories": [{"category": k, "amount": money_float(v)} for k, v in expense_breakdown.items()],
        "expenses": [_expense_row(e) for e in newest],  # the page shows the newest 100
        "expenses_count": len(expenses),  # how many the period has in all (the full list: GET /api/finance/expenses)
    }




def _expense_row(e: Expense) -> dict:
    return {
        "id": e.id,
        "branch_id": e.branch_id,
        "branch_name_en": e.branch.name_en if e.branch else "",
        "category": e.category,
        "description": e.description,
        "amount": e.amount,
        "payment_method": e.payment_method,
        "expense_date": e.expense_date.isoformat(),
        "reference_no": e.reference_no,
        "etag": expense_etag(e),
    }


def list_expenses(db: Session, branch_id: Optional[int], days: int, date_from: Optional[date], date_to: Optional[date]) -> dict:
    """Every expense of the period (same filters as the summary, newest first): the CSV export needs them all."""
    start, end = report_period(days, date_from, date_to)
    q = db.query(Expense).filter(Expense.expense_date >= start, Expense.expense_date <= end, Expense.category != "supplier_payment")
    if branch_id:
        q = q.filter(Expense.branch_id == branch_id)
    rows = q.options(joinedload(Expense.branch)).order_by(Expense.expense_date.desc(), Expense.id.desc()).all()
    # a row says which drawer counted it, so a reader of the log can tell "no drawer counted this" from "the till
    # paid it and the day's figures already have it" - the daily closing has always answered that, the log did not
    from app.modules.pos.shift_read_model import drawer_counted  # local import: finance is a leaf here
    out = []
    for e in rows:
        row = _expense_row(e)
        row["shift_id"] = e.shift_id
        row["counted_by_drawer"] = (drawer_counted(db, e.branch_id, e.created_at, e.shift_id)
                                    if e.payment_method == "cash" else None)
        out.append(row)
    elsewhere = expenses_written_elsewhere(db, start, end, branch_id)
    return {"expenses": out, "count": len(out),
            # written inside this period and dated another one: the register states it the way the daily closing does,
            # so a reader who only sees the register learns it rather than meeting the money on a day it does not
            # belong to (#2146)
            "written_here_dated_elsewhere": {"count": elsewhere["count"],
                                             "total": money_float(elsewhere["total"]),
                                             "cash": money_float(elsewhere["cash"])}}


def written_elsewhere_block(rows: list, start: date, end: date) -> dict:
    """Of the expenses written inside this window, the ones whose own date falls outside it (#2146).

    One implementation for the two pages that have to say the same thing: the daily closing states the block for its
    day, the expense register states it for its period, and neither may work it out a second way. The figures a page
    prints as the period's expenses stay on `expense_date` - the column the register, the profit and loss and the
    ledger all read - and this block is the cash that left a drawer on the written day and belongs to another one,
    stated beside them instead of dropped."""
    out = [e for e in rows if e.expense_date < start or e.expense_date > end]
    return {"rows": out, "count": len(out),
            "total": sum((D(e.amount) for e in out), Decimal("0")),
            "cash": sum((D(e.amount) for e in out if e.payment_method == "cash"), Decimal("0"))}


def expenses_written_elsewhere(db: Session, start: date, end: date, branch_id: Optional[int]) -> dict:
    """The same block, read from the table: the expenses written in `start..end` and dated outside it."""
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    q = (db.query(Expense)
         .filter(Expense.created_at >= lo, Expense.created_at < hi, Expense.category != "supplier_payment"))
    if branch_id:
        q = q.filter(Expense.branch_id == branch_id)
    return written_elsewhere_block(q.order_by(Expense.id).all(), start, end)


def _check_expense(db: Session, payload: ExpenseCreate, keep_branch_id: Optional[int] = None,
                   keep_category: Optional[str] = None) -> None:
    if payload.category in finance_ledger.PURCHASE_CATEGORIES and payload.category != keep_category:
        # a row written before this category was refused keeps its category, so its amount or description can still be
        # corrected; only a new purchase row is turned away, and the answer says where the purchase belongs
        raise ApiError(400, "purchase_needs_receipt", PURCHASE_NEEDS_RECEIPT)
    if payload.category not in EXPENSE_CATEGORIES and payload.category != keep_category:
        raise ApiError(400, "expense_category_invalid", "Unknown expense category")
    if payload.payment_method not in EXPENSE_PAYMENT_METHODS:
        # its own code: the sales line's wording names the methods a sale accepts, and an expense accepts bank
        raise ApiError(400, "expense_payment_method_invalid",
                       "Expense payment method must be cash, bank, bank transfer, instapay, card or wallet.")
    if money_float(D(payload.amount)) <= 0:
        # 0.004 passes "greater than 0" but rounds to 0.00: a zero expense that looks like a real row
        raise ApiError(400, "amount_too_small", "Expense amount must be at least 0.01")
    br = db.query(Branch).filter(Branch.id == payload.branch_id).first()
    if not br:
        raise ApiError(404, "branch_not_found", "Branch not found")
    if not br.is_active and payload.branch_id != keep_branch_id:
        raise ApiError(400, "branch_inactive", "This branch is deactivated and takes no new expenses.")
    if payload.expense_date and payload.expense_date > clock.today() + timedelta(days=1):
        raise ApiError(400, "expense_date_future", "Expense date is in the future")


def _enforce_cash_threshold(db: Session, payload: ExpenseCreate, user: User, exclude_id: Optional[int] = None,
                            keep_date: Optional[date] = None) -> None:
    """Staff with the finance capability follow the same cash-out approval limit as the shift drawer.

    Cash above the limit (this person's cash expenses on that date plus this one) must go through the shift
    cash-out request so the owner approves it. The owner is never limited; the grantable "see expected cash"
    capability is not the owner and does not lift the limit.
    """
    if payload.payment_method != "cash" or payload.category == "supplier_payment" or is_owner(user):
        return
    limit = _cash_out_threshold(db)
    if limit <= 0:
        return
    day = payload.expense_date or keep_date or clock.today()  # an edit without a date keeps the row's own day
    q = db.query(Expense).filter(Expense.recorded_by == user.id, Expense.payment_method == "cash",
                                 Expense.category != "supplier_payment", Expense.expense_date == day)
    if exclude_id:
        q = q.filter(Expense.id != exclude_id)
    already = sum((D(e.amount) for e in q.all()), Decimal("0"))
    if already + money_round(D(payload.amount)) > limit:
        raise ApiError(
            403, "expense_cash_over_limit",
            f"Cash expense is above the approval limit ({limit:.2f} EGP). Send it as a shift cash-out request for the owner to approve.",
        )


def create_expense(db: Session, current_user: User, payload: ExpenseCreate) -> dict:
    _check_expense(db, payload)
    assert_expense_day_open(db, payload.expense_date or clock.today())
    with WRITE_LOCK:
        pg_serialize(db, f"expense:{current_user.id}:{payload.branch_id}", "expenses", payload.branch_id)
        # A double-click or a retry within a few seconds returns the expense the first request made.
        dup = (db.query(Expense)
               .filter(Expense.branch_id == payload.branch_id, Expense.category == payload.category,
                       Expense.description == payload.description.strip(), Expense.amount == money_float(D(payload.amount)),
                       Expense.payment_method == payload.payment_method, Expense.reference_no == payload.reference_no,
                       Expense.expense_date == (payload.expense_date or clock.today()), Expense.recorded_by == current_user.id,
                       Expense.created_at >= window_start())
               .order_by(Expense.id.desc()).first())
        if dup:
            return {"id": dup.id, "amount": dup.amount}
        _enforce_cash_threshold(db, payload, current_user)
        drawer = None
        if payload.payment_method == "cash":
            if payload.shift_id:
                drawer = db.query(Shift).filter(Shift.id == payload.shift_id, Shift.branch_id == payload.branch_id,
                                                Shift.status == "open").first()
                if drawer is None:
                    raise ApiError(400, "shift_not_open", "That drawer has no open shift in this branch.")
                if not user_holds_drawer(db, drawer, current_user):
                    raise ApiError(403, "expense_not_your_drawer",
                                   "That drawer belongs to someone else. Open a shift on your own drawer, or choose your own drawer.")
            else:
                drawer = open_drawer_or_none(db, payload.branch_id, current_user)
        exp = Expense(
            branch_id=payload.branch_id,
            shift_id=drawer.id if drawer else None,
            category=payload.category,
            description=payload.description.strip(),
            amount=money_for_column(Expense.amount, D(payload.amount)),
            payment_method=payload.payment_method,
            expense_date=payload.expense_date or clock.today(),
            reference_no=payload.reference_no,
            recorded_by=current_user.id,
        )
        db.add(exp)
        db.flush()
        log_audit(db, "EXPENSE_RECORDED", "expense", str(exp.id), f"{exp.category}: {exp.amount:.2f} EGP", user=current_user)
        if finance_ledger.defaulted_expense_account(exp.category):
            log_audit(db, "EXPENSE_CATEGORY_DEFAULTED", "expense", str(exp.id),
                      f"{exp.category} has no account of its own in the chart, so it is booked to "
                      f"{finance_ledger.DEFAULT_EXPENSE_ACCOUNT} (miscellaneous).",
                      user=current_user, severity="warning")
        db.commit()
        return {"id": exp.id, "amount": exp.amount}


_EXPENSE_EDITABLE = ("branch_id", "category", "description", "amount", "payment_method", "expense_date", "reference_no")


def expense_etag(e: Expense) -> str:
    return make_etag(e, _EXPENSE_EDITABLE)


def update_expense(db: Session, current_user: User, expense_id: int, payload: ExpenseCreate, if_match: Optional[str],
                   request=None) -> dict:
    with WRITE_LOCK:
        return _update_expense_locked(expense_id, payload, db, current_user, if_match, request)


def _assert_drawer_open(db: Session, exp: Expense, new_method: Optional[str] = None) -> None:
    """A cash expense of a closed shift is frozen: the shift's expected cash and variance were stored at close, and the
    drawer path (cash-out void) refuses the same change with shift_closed. An untagged row is part of a closed
    drawer's figures just the same (shift_read_model.drawer_condition counts shift_id NULL rows by branch and
    window), so a row recorded inside a closed shift's window freezes the moment cash is involved."""
    if exp.payment_method != "cash" and new_method != "cash":
        return
    if exp.shift_id is not None:
        shift = db.query(Shift).filter(Shift.id == exp.shift_id).first()
        if shift is not None and shift.status != "open":
            raise ApiError(409, "expense_shift_closed", "This cash expense belongs to a closed shift and cannot be changed.")
        return
    closed = (db.query(Shift).filter(Shift.branch_id == exp.branch_id, Shift.status != "open",
                                     Shift.closed_at.isnot(None), Shift.opened_at <= exp.created_at,
                                     Shift.closed_at >= exp.created_at).first())
    if closed is not None:
        raise ApiError(409, "expense_shift_closed", "This cash expense belongs to a closed shift and cannot be changed.")


def _assert_not_payroll_expense(db: Session, exp: Expense) -> None:
    """A payroll expense is the ledger side of one payroll payment. Editing or deleting it would leave the employee
    paid on the payroll sheet and unpaid in the books (and a re-run pays nobody, because the payment row stands)."""
    from app.models import PayrollPayment  # imported here: the finance module does not otherwise need payroll rows
    if db.query(PayrollPayment.id).filter(PayrollPayment.expense_id == exp.id).first():
        raise ApiError(409, "payroll_expense_locked",
                       "This expense is a payroll payment recorded by the payroll run. It cannot be edited or deleted here.")


def _update_expense_locked(expense_id, payload, db, current_user, if_match, request=None):
    exp = db.query(Expense).filter(Expense.id == expense_id).with_for_update().first()
    if not exp or exp.category == "supplier_payment":
        raise ApiError(404, "expense_not_found", "Expense not found")
    if not in_own_branch(current_user, exp.branch_id):
        # A money write refused on branch grounds leaves an audit row; the answer stays a plain 404.
        log_denied(current_user, request, "own branch")
        raise ApiError(404, "expense_not_found", "Expense not found")
    if not if_match_ok(if_match, expense_etag(exp)):
        raise ApiError(412, "expense_changed_elsewhere", PRECONDITION_DETAIL)
    _check_expense(db, payload, keep_branch_id=exp.branch_id, keep_category=exp.category)
    _assert_not_payroll_expense(db, exp)
    _assert_drawer_open(db, exp, payload.payment_method)
    assert_expense_day_open(db, exp.expense_date)  # the old date and the new one must both be in open months
    assert_expense_day_open(db, payload.expense_date)
    _enforce_cash_threshold(db, payload, current_user, exclude_id=exp.id, keep_date=exp.expense_date)
    before = f"{exp.category} {exp.amount:.2f} {exp.expense_date}"
    if exp.shift_id is not None and exp.branch_id != payload.branch_id:
        exp.shift_id = None  # the drawer tag belongs to the old branch's shift; a tag from another branch counts nowhere
    exp.branch_id = payload.branch_id
    exp.category = payload.category
    exp.description = payload.description.strip()
    exp.amount = money_float(D(payload.amount))
    exp.payment_method = payload.payment_method
    exp.expense_date = payload.expense_date or exp.expense_date
    exp.reference_no = payload.reference_no
    log_audit(db, "EXPENSE_UPDATED", "expense", str(exp.id), f"{before} -> {exp.category} {exp.amount:.2f} {exp.expense_date}", user=current_user)
    if finance_ledger.defaulted_expense_account(exp.category):
        log_audit(db, "EXPENSE_CATEGORY_DEFAULTED", "expense", str(exp.id),
                  f"{exp.category} has no account of its own in the chart, so it is booked to "
                  f"{finance_ledger.DEFAULT_EXPENSE_ACCOUNT} (miscellaneous).",
                  user=current_user, severity="warning")
    db.commit()
    return {"id": exp.id, "amount": exp.amount, "etag": expense_etag(exp)}


def delete_expense(db: Session, current_user: User, expense_id: int, if_match: Optional[str], request=None) -> dict:
    with WRITE_LOCK:
        return _delete_expense_locked(expense_id, db, current_user, if_match, request)


def _delete_expense_locked(expense_id, db, current_user, if_match, request=None):
    exp = db.query(Expense).filter(Expense.id == expense_id).with_for_update().first()
    if not exp or exp.category == "supplier_payment":
        raise ApiError(404, "expense_not_found", "Expense not found")
    if not in_own_branch(current_user, exp.branch_id):
        # Same rule as update: the cross-branch deny is audited, the response stays a plain 404.
        log_denied(current_user, request, "own branch")
        raise ApiError(404, "expense_not_found", "Expense not found")
    if not if_match_ok(if_match, expense_etag(exp)):
        raise ApiError(412, "expense_changed_elsewhere", PRECONDITION_DETAIL)
    _assert_not_payroll_expense(db, exp)
    _assert_drawer_open(db, exp)
    assert_expense_day_open(db, exp.expense_date)
    log_audit(db, "EXPENSE_DELETED", "expense", str(exp.id), f"{exp.category} {exp.amount:.2f} {exp.expense_date} {exp.description}", user=current_user)
    db.query(CashOutRequest).filter(CashOutRequest.expense_id == exp.id).update({"expense_id": None})
    db.delete(exp)
    db.commit()
    return {"deleted": True}
