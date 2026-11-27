"""Finance: summary and expenses."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Header, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import clock
from app.modules.finance.accounting import sale_effects, totals as acct_totals
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK, get_db
from app.shared.dedupe import pg_serialize, window_start
from app.models import (
    Branch,
    CashOutRequest,
    Customer,
    Expense,
    PurchaseOrder,
    Supplier,
    SupplierPayment,
    User,
)
from app.core.permissions import can_see_expected_cash
from app.modules.analytics.report_export import report_period
from app.schemas import ExpenseCreate
from app.core.security import in_own_branch, log_audit, require_capability
from app.shared.services import D, money_float, money_round

router = APIRouter()


EXPENSE_CATEGORIES = {"rent", "utilities", "salaries", "maintenance", "marketing", "other", "purchase", "backup"}
EXPENSE_PAYMENT_METHODS = {"cash", "bank_transfer", "instapay", "card", "wallet"}


@router.get("/api/finance/summary")
def finance_summary(
    branch_id: Optional[int] = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    start, end = report_period(days, date_from, date_to)
    since = datetime.combine(start, datetime.min.time())
    until = datetime.combine(end + timedelta(days=1), datetime.min.time())
    exp_q = db.query(Expense).filter(Expense.expense_date >= start, Expense.expense_date <= end, Expense.category != "supplier_payment")
    pay_q = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= since, SupplierPayment.paid_at < until)
    if branch_id:
        exp_q = exp_q.filter(Expense.branch_id == branch_id)
        pay_q = pay_q.join(PurchaseOrder, SupplierPayment.purchase_order_id == PurchaseOrder.id).filter(
            PurchaseOrder.branch_id == branch_id
        )

    expenses = exp_q.order_by(Expense.expense_date.desc(), Expense.id.desc()).all()
    effects = sale_effects(db, since, until, branch_id)  # revenue net of tax, refunds on the refund day (accounting.py)
    t = acct_totals(effects)

    revenue = t["revenue"]
    tax_collected = t["tax"]
    cogs = t["cogs"]
    gross_profit = revenue - cogs
    operating_expenses = sum((D(e.amount) for e in expenses), Decimal("0"))
    salaries_recorded = sum((D(e.amount) for e in expenses if e.category == "salaries"), Decimal("0"))
    supplier_payments_out = sum((D(p.amount) for p in pay_q.all()), Decimal("0"))
    # Cash view: what actually came in (tax included, refunds paid back) and went out in the period.
    cash_in = sum((r["sign"] * r["total"] for r in effects if r["payment_method"] != "credit"), Decimal("0"))
    cash_net = cash_in - operating_expenses - supplier_payments_out

    users_q = db.query(User).filter(User.is_active == True)  # noqa: E712
    if branch_id:
        users_q = users_q.filter(User.branch_id == branch_id)
    payroll_monthly = sum((D(u.salary or 0) for u in users_q.all()), Decimal("0"))
    period_days = (end - start).days + 1
    payroll_estimate = (payroll_monthly * Decimal(period_days) / Decimal("30")).quantize(Decimal("0.01"))
    payroll_unrecorded = max(payroll_estimate - salaries_recorded, Decimal("0"))
    # Accrual view: goods cost is already in COGS when sold, so supplier payments are NOT subtracted again.
    # Payroll: recorded salaries are in operating expenses; the part not yet recorded is deducted as a labelled estimate.
    net_before_estimate = gross_profit - operating_expenses
    net_profit = net_before_estimate - payroll_unrecorded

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
    branch_names = {b.id: b for b in db.query(Branch).filter(Branch.id.in_(list(by_branch.keys()) or [0])).all()}
    branches_out = [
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

    supplier_debts = D(db.query(func.coalesce(func.sum(Supplier.balance_due), 0.0)).scalar() or 0)
    customer_debts = D(db.query(func.coalesce(func.sum(Customer.debt_balance), 0.0)).scalar() or 0)

    return {
        "period_days": period_days,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "pnl": {
            "revenue": money_float(revenue),
            "cogs": money_float(cogs),
            "gross_profit": money_float(gross_profit),
            "gross_margin_pct": round(float(gross_profit / revenue * Decimal("100")), 1) if revenue > Decimal("0") else 0.0,
            "operating_expenses": money_float(operating_expenses),
            "salaries_recorded": money_float(salaries_recorded),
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
        "expenses": [
            {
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
            for e in expenses[:100]
        ],
    }


def _check_expense(db: Session, payload: ExpenseCreate, keep_branch_id: Optional[int] = None) -> None:
    if payload.category not in EXPENSE_CATEGORIES:
        raise HTTPException(status_code=400, detail="Unknown expense category")
    if payload.payment_method not in EXPENSE_PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Unknown payment method")
    if money_float(D(payload.amount)) <= 0:
        # 0.004 passes "greater than 0" but rounds to 0.00: a zero expense that looks like a real row
        raise HTTPException(status_code=400, detail="Expense amount must be at least 0.01")
    br = db.query(Branch).filter(Branch.id == payload.branch_id).first()
    if not br:
        raise HTTPException(status_code=404, detail="Branch not found")
    if not br.is_active and payload.branch_id != keep_branch_id:
        raise HTTPException(status_code=400, detail="هذا الفرع موقوف. مينفعش تتسجل عليه مصروفات جديدة. (Branch is deactivated.)")
    if payload.expense_date and payload.expense_date > clock.today() + timedelta(days=1):
        raise HTTPException(status_code=400, detail="Expense date is in the future")


def _enforce_cash_threshold(db: Session, payload: ExpenseCreate, user: User, exclude_id: Optional[int] = None) -> None:
    """Staff with the finance capability follow the same cash-out approval limit as the shift drawer.

    Cash above the limit (this person's cash expenses on that date plus this one) must go through the shift
    cash-out request so the owner approves it. The owner, who sees the expected cash, is never limited.
    """
    from app.modules.pos.api.shifts import _cash_out_threshold  # lazy: shifts imports this module's helpers elsewhere
    if payload.payment_method != "cash" or payload.category == "supplier_payment" or can_see_expected_cash(user):
        return
    limit = _cash_out_threshold(db)
    if limit <= 0:
        return
    day = payload.expense_date or clock.today()
    q = db.query(Expense).filter(Expense.recorded_by == user.id, Expense.payment_method == "cash",
                                 Expense.category != "supplier_payment", Expense.expense_date == day)
    if exclude_id:
        q = q.filter(Expense.id != exclude_id)
    already = sum((D(e.amount) for e in q.all()), Decimal("0"))
    if already + money_round(D(payload.amount)) > limit:
        raise HTTPException(
            status_code=403,
            detail=f"المصروف النقدي أعلى من حد الموافقة ({limit:.2f} جنيه). سجّله كطلب سحب من الدرج ليوافق عليه المالك. (Cash above the approval limit: send it as a shift cash-out request.)",
        )


@router.post("/api/finance/expenses")
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    _check_expense(db, payload)
    with WRITE_LOCK:
        pg_serialize(db, f"expense:{current_user.id}:{payload.branch_id}")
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
        exp = Expense(
            branch_id=payload.branch_id,
            category=payload.category,
            description=payload.description.strip(),
            amount=money_float(D(payload.amount)),
            payment_method=payload.payment_method,
            expense_date=payload.expense_date or clock.today(),
            reference_no=payload.reference_no,
            recorded_by=current_user.id,
        )
        db.add(exp)
        db.flush()
        log_audit(db, "EXPENSE_RECORDED", "expense", str(exp.id), f"{exp.category}: {exp.amount:.2f} EGP", user=current_user)
        db.commit()
        return {"id": exp.id, "amount": exp.amount}


_EXPENSE_EDITABLE = ("branch_id", "category", "description", "amount", "payment_method", "expense_date", "reference_no")


def expense_etag(e: Expense) -> str:
    return make_etag(e, _EXPENSE_EDITABLE)


@router.put("/api/finance/expenses/{expense_id}")
def update_expense(
    expense_id: int,
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        return _update_expense_locked(expense_id, payload, db, current_user, if_match)


def _update_expense_locked(expense_id, payload, db, current_user, if_match):
    exp = db.query(Expense).filter(Expense.id == expense_id).with_for_update().first()
    if not exp or exp.category == "supplier_payment" or not in_own_branch(current_user, exp.branch_id):
        raise HTTPException(status_code=404, detail="Expense not found")
    if not if_match_ok(if_match, expense_etag(exp)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
    _check_expense(db, payload, keep_branch_id=exp.branch_id)
    _enforce_cash_threshold(db, payload, current_user, exclude_id=exp.id)
    before = f"{exp.category} {exp.amount:.2f} {exp.expense_date}"
    exp.branch_id = payload.branch_id
    exp.category = payload.category
    exp.description = payload.description.strip()
    exp.amount = money_float(D(payload.amount))
    exp.payment_method = payload.payment_method
    exp.expense_date = payload.expense_date or exp.expense_date
    exp.reference_no = payload.reference_no
    log_audit(db, "EXPENSE_UPDATED", "expense", str(exp.id), f"{before} -> {exp.category} {exp.amount:.2f} {exp.expense_date}", user=current_user)
    db.commit()
    return {"id": exp.id, "amount": exp.amount, "etag": expense_etag(exp)}


@router.delete("/api/finance/expenses/{expense_id}")
def delete_expense(
    expense_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        return _delete_expense_locked(expense_id, db, current_user, if_match)


def _delete_expense_locked(expense_id, db, current_user, if_match):
    exp = db.query(Expense).filter(Expense.id == expense_id).with_for_update().first()
    if not exp or exp.category == "supplier_payment" or not in_own_branch(current_user, exp.branch_id):
        raise HTTPException(status_code=404, detail="Expense not found")
    if not if_match_ok(if_match, expense_etag(exp)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
    log_audit(db, "EXPENSE_DELETED", "expense", str(exp.id), f"{exp.category} {exp.amount:.2f} {exp.expense_date} {exp.description}", user=current_user)
    db.query(CashOutRequest).filter(CashOutRequest.expense_id == exp.id).update({"expense_id": None})
    db.delete(exp)
    db.commit()
    return {"deleted": True}
