"""Payroll run: pay every employee of a locked payroll month in one action.

The amounts come from the snapshot frozen when the month was locked (net pay = pay + bonus - advance installments), never
from live figures. Each payment creates a `salaries` expense dated the last day of that month, so the profit and loss
(which then stops estimating payroll) and the ledger see it. One payment per employee and month: running it again only
pays whoever is still unpaid. A month closed in the books (modules/finance/period_close.py) must be reopened first."""
from datetime import date, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import EmployeeAdvance, Expense, PayrollPayment, User
from app.modules.finance.finance_service import EXPENSE_PAYMENT_METHODS
from app.modules.finance.period_close import assert_expense_day_open, month_bounds
from app.modules.hr.attendance_report_service import locked_snapshot, month_report
from app.shared.dedupe import pg_serialize
from app.shared.services import D, money_float, money_round


def _net(e: dict) -> float:
    # statutory fields are absent in snapshots frozen before they existed: .get(..., 0) keeps those months unchanged
    return money_float(money_round(D(str(e.get("total_pay", 0))) + D(str(e.get("bonus_amount", 0))) - D(str(e.get("advance_deduction", 0)))
                                   - D(str(e.get("insurance_employee", 0))) - D(str(e.get("income_tax", 0)))))


def withheld(db: Session, e: dict) -> dict:
    """What came off this employee's pay, from the frozen sheet: the gross (pay + bonus), the employee's insurance and
    income tax, and the part of the advance installments that belong to advances whose own cash movement is posted.
    Installments of older advances (not posted) stay out: those are still entered by hand."""
    ids = [ln["advance_id"] for ln in e.get("advance_lines", []) if ln.get("advance_id")]
    posted = {i for (i,) in db.query(EmployeeAdvance.id).filter(EmployeeAdvance.id.in_(ids or [0]), EmployeeAdvance.ledger_booked == True).all()} if ids else set()  # noqa: E712
    booked = sum((D(str(ln["amount"])) for ln in e.get("advance_lines", []) if ln.get("advance_id") in posted), D(0))
    return {"gross_amount": money_float(money_round(D(str(e.get("total_pay", 0))) + D(str(e.get("bonus_amount", 0))))),
            "insurance_withheld": money_float(money_round(D(str(e.get("insurance_employee", 0))))),
            "tax_withheld": money_float(money_round(D(str(e.get("income_tax", 0))))),
            "advance_booked": money_float(money_round(booked)),
            # the employer's own share is a cost of this pay, accrued on the same day (6150 / 2220), not withheld
            "employer_insurance": money_float(money_round(D(str(e.get("insurance_employer", 0)))))}


def _rows(db: Session, month: str, current_user: Optional[User] = None) -> tuple[list[dict], bool]:
    """The month's employee rows, and whether they are the frozen ones.

    A locked month pays from the snapshot taken when it was locked. An open month is computed live, so the owner can see
    what the month will pay and pay it before its last day: some pharmacies pay on the last day and some pay after it,
    and a program that only allows the second turns a mid-month salary into a general expense, which distorts the profit
    and loss and never accrues the withheld insurance and tax (#1319)."""
    month_bounds(month)
    snap = locked_snapshot(db, month)
    if snap is not None:
        return snap, True
    rep = month_report(db, current_user, month, None, 10, live=True)
    return list(rep.get("employees") or []), False


def run_status(db: Session, month: str, current_user: Optional[User] = None) -> dict:
    snap, locked = _rows(db, month, current_user)
    paid = {p.user_id: p for p in db.query(PayrollPayment).filter(PayrollPayment.month == month).all()}
    emps = []
    for e in snap:
        net = _net(e)
        p = paid.get(e["user_id"])
        emps.append({"user_id": e["user_id"], "name_en": e.get("name_en", ""), "name_ar": e.get("name_ar", ""), "net_pay": net,
                     "paid": bool(p), "paid_amount": money_float(D(str(p.amount))) if p else None,
                     "paid_at": p.paid_at.isoformat() if p and p.paid_at else None})
    due = [x for x in emps if not x["paid"] and x["net_pay"] > 0]
    # unpaid employees with nothing to pay (installments >= pay + bonus): never hidden, so the month is not read as finished.
    # Listing them pays nothing; when the month is settled their unrecovered installments move to the end of the schedule (issue 447).
    # An employee with nothing to pay is listed with the reason it is nothing. Installments covering the pay is one
    # cause; a row that is zero for another reason is another, and the screen must not blame advances for that (it did).
    advance_by_user = {e["user_id"]: D(str(e.get("advance_deduction", 0) or 0)) for e in snap}
    no_pay = [{"user_id": x["user_id"], "name_en": x["name_en"], "name_ar": x["name_ar"], "net_pay": x["net_pay"],
               "reason": "advance" if advance_by_user.get(x["user_id"], D(0)) > 0 else "nothing_due"}
              for x in emps if not x["paid"] and x["net_pay"] <= 0]
    # The employer's own insurance share is a cost of the month, accrued by the run (Dr 6150, Cr 2220) with no cash
    # movement; paying the authority is a separate entry that closes 2220 (issue filed). An employee with no
    # percentage anywhere accrues nothing and is listed here, so the month is never silently short.
    employer_total = money_float(sum((D(str(e.get("insurance_employer", 0))) for e in snap), D(0)))
    employer_missing = [{"user_id": e["user_id"], "name_en": e.get("name_en", ""), "name_ar": e.get("name_ar", "")}
                        for e in snap if e.get("insurance_employer_missing") and _net(e) > 0]
    return {"month": month, "locked": locked, "employees": emps, "total_net": money_float(sum((D(str(x["net_pay"])) for x in emps), D(0))),
            "insurance_employer_total": employer_total,
            "insurance_employer_missing_count": len(employer_missing),
            "insurance_employer_missing": employer_missing,
            "total_paid": money_float(sum((D(str(x["paid_amount"])) for x in emps if x["paid"]), D(0))),
            "unpaid_count": len(due), "unpaid_total": money_float(sum((D(str(x["net_pay"])) for x in due), D(0))),
            # what a locked month still owes: the figure a closed month carries as "unpaid, still due" beside what it paid,
            # so the liability never disappears from the report while it is real (#1319)
            "unpaid_after_lock": money_float(sum((D(str(x["net_pay"])) for x in due), D(0))) if locked else 0.0,
            "no_pay_count": len(no_pay), "no_pay_employees": no_pay,
            "no_pay_advance_count": len([x for x in no_pay if x["reason"] == "advance"]),
            "no_pay_nothing_due_count": len([x for x in no_pay if x["reason"] != "advance"])}


def run_payroll(db: Session, user: User, month: str, payment_method: str, branch_fallback: Optional[int]) -> dict:
    if payment_method not in EXPENSE_PAYMENT_METHODS:
        # its own code, for the same reason as the expense one: the accepted set is not the sale's
        raise ApiError(400, "payroll_payment_method_invalid",
                       "Payroll payment method must be cash, bank, bank transfer, instapay, card or wallet.")
    first, next_first = month_bounds(month)
    # the money moved today, so the expense is dated today; a month that is already over keeps its own last day, because
    # the cost belongs to the month it was earned in and no document is ever dated in the future (#1319)
    pay_day: date = min(clock.today(), next_first - timedelta(days=1))
    with WRITE_LOCK:
        pg_serialize(db, f"payroll-run:{month}", "payroll", month)  # two workers running the same month take turns; the second pays nobody twice
        snap, _locked = _rows(db, month, user)
        assert_expense_day_open(db, pay_day)
        done = {p.user_id for p in db.query(PayrollPayment.user_id).filter(PayrollPayment.month == month).all()}
        paid_now, total = 0, D(0)
        for e in snap:
            net = _net(e)
            if e["user_id"] in done or net <= 0:
                continue
            branch = e.get("branch_id") or branch_fallback
            if not branch:
                raise ApiError(400, "branch_invalid", "Branch not found.")
            exp = Expense(branch_id=branch, category="salaries", description=f"Payroll {month} - {e.get('name_en') or e['user_id']}"[:255],
                          amount=net, payment_method=payment_method, expense_date=pay_day, reference_no=f"PAY-{month}-{e['user_id']}",
                          recorded_by=user.id)
            db.add(exp)
            db.flush()
            db.add(PayrollPayment(month=month, user_id=e["user_id"], amount=net, payment_method=payment_method, expense_id=exp.id, paid_by=user.id,
                                 **withheld(db, e)))
            paid_now += 1
            total += D(str(net))
        log_audit(db, "PAYROLL_RUN", "payroll_month", month, f"Paid {paid_now} employees, {money_float(total):.2f} EGP by {payment_method}", user=user)
        db.commit()
    return {"month": month, "paid_now": paid_now, "total_paid_now": money_float(total), **run_status(db, month, user)}
