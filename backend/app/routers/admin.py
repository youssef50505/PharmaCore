import hashlib
import json
import sqlite3
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session, joinedload

from pydantic import BaseModel

from ..monthcheck import check_year_month
from ..backups import (
    BACKUP_SUFFIXES, DUMP_SUFFIX, backup_kind, consistent_backup, create_backup_file,
    encrypt_backup, inspect_backup, list_backup_files, live_sqlite_path, materialize_backup,
    pg_dump_to, pg_restore_from, pg_tools_available,
)
from ..accounting import sale_effects, totals as acct_totals
from ..concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from ..guards import export_guard_dependency
from ..dedupe import pg_serialize, window_start
from ..database import BACKUP_DIR, SessionLocal, WRITE_LOCK, engine, get_db
from ..models import (
    Attendance,
    AuditLog,
    Branch,
    CashOutRequest,
    Customer,
    Expense,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    SalaryHistory,
    Sale,
    SaleItem,
    SaleReturn,
    StockMovement,
    StockTransfer,
    Supplier,
    SupplierPayment,
    SystemSetting,
    User,
    WorkSession,
)
from ..schemas import (
    AttendanceCorrection,
    BranchCreate,
    BranchUpdate,
    ExpenseCreate,
    PermissionOverridesUpdate,
    SettingsUpdate,
    StockTransferCreate,
    UserCreate,
    UserUpdate,
)
from ..permissions import (
    PAGE_PREFIX,
    ALL_PAGES,
    CAPABILITIES,
    OVERRIDE_KEYS,
    ROLES,
    can_see_expected_cash,
    can_see_profit,
    effective_roles,
    is_owner,
    parse_override_list,
    permissions_for,
    valid_role,
)
from .. import clock
from ..settings_rules import audit_summary, validate_settings
from ..alerts import MUTABLE_CATEGORIES, get_muted, scan_alerts, scan_if_due, set_muted, visible_notifications as _visible_notifications
from ..search import escape_like, normalize_query
from ..security import get_current_user, hash_password, in_own_branch, log_audit, require_capability, require_roles
from ..services import (
    D,
    get_settings_dict,
    allocate_fefo_batches,
    atomic_deduct_batch,
    build_excel_report,
    build_pdf_report,
    money_float,
    money_round,
    next_sequence_number,
    sanitize_csv_cell,
)

router = APIRouter()


# =========================
# 9. FINANCIAL MANAGEMENT
# =========================
EXPENSE_CATEGORIES = {"rent", "utilities", "salaries", "maintenance", "marketing", "other", "purchase", "backup"}
EXPENSE_PAYMENT_METHODS = {"cash", "bank_transfer", "instapay", "card", "wallet"}


SALES_EXPORT_CAP = 5000


def _period(days: int, date_from: Optional[date], date_to: Optional[date]) -> tuple[date, date]:
    end = date_to or clock.today()
    start = date_from or (end - timedelta(days=days - 1))
    if start > end:
        raise HTTPException(status_code=400, detail="date_from must be before date_to")
    if (end - start).days > 730:
        raise HTTPException(status_code=400, detail="Period too long (max 2 years)")
    return start, end


@router.get("/api/finance/summary")
def finance_summary(
    branch_id: Optional[int] = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    start, end = _period(days, date_from, date_to)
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
    from .shifts import _cash_out_threshold  # lazy: shifts imports this module's helpers elsewhere
    if payload.payment_method != "cash" or payload.category == "supplier_payment" or can_see_expected_cash(user):
        return
    limit = _cash_out_threshold(db)
    if limit <= 0:
        return
    day = payload.expense_date or date.today()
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


# =========================
# 10. EMPLOYEES, USERS & ATTENDANCE
# =========================
EMPLOYMENT_FIELDS = ("hire_date", "termination_date", "contract_type", "contract_end_date", "contract_notes")


def employment_view(u: User, viewer: User) -> dict:
    """Hire/termination dates and contract terms are owner-only; everyone else gets empty values."""
    if not is_owner(viewer):
        return {"hire_date": None, "termination_date": None, "contract_type": "", "contract_end_date": None, "contract_notes": ""}
    return {
        "hire_date": u.hire_date.isoformat() if u.hire_date else None,
        "termination_date": u.termination_date.isoformat() if u.termination_date else None,
        "contract_type": u.contract_type or "",
        "contract_end_date": u.contract_end_date.isoformat() if u.contract_end_date else None,
        "contract_notes": u.contract_notes or "",
    }


@router.get("/api/users")
def list_users(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    q = db.query(User).options(joinedload(User.branch))
    if current_user.role != "admin" and current_user.branch_id:
        q = q.filter(User.branch_id == current_user.branch_id)  # a shift manager sees his own branch only
    users = q.order_by(User.id.asc()).offset(offset).limit(limit).all()
    out = []
    for u in users:
        sales_stats = (
            db.query(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
            .filter(Sale.cashier_id == u.id, Sale.status == "completed")
            .first()
        )
        out.append(
            {
                "id": u.id,
                "username": u.username,
                "full_name_en": u.full_name_en,
                "full_name_ar": u.full_name_ar,
                "email": u.email,
                "phone": u.phone,
                "role": u.role,
                "branch_id": u.branch_id,
                "branch_name_en": u.branch.name_en if u.branch else "",
                "branch_name_ar": u.branch.name_ar if u.branch else "",
                "salary": u.salary if current_user.role == "admin" else 0.0,
                "shift_schedule": u.shift_schedule,
                "weekly_off": u.weekly_off or "Friday",
                "overtime_limit_hours": u.overtime_limit_hours if current_user.role == "admin" else None,
                "overtime_multiplier": u.overtime_multiplier if current_user.role == "admin" else None,
                "is_active": u.is_active,
                "etag": user_etag(u),
                **employment_view(u, current_user),
                # Flags a non-admin account without a branch so the owner can fix it from the staff page.
                "needs_branch": u.branch_id is None and not is_owner(u),
                "perm_allow": sorted(parse_override_list(u.perm_allow)),
                "perm_deny": sorted(parse_override_list(u.perm_deny)),
                "last_login": u.last_login.isoformat() if u.last_login else None,
                "has_pin": bool(u.pin_hash),
                "sales_count": int(sales_stats[0] or 0),
                "sales_total": money_float(D(sales_stats[1] or 0)) if current_user.role == "admin" else 0.0,
            }
        )
    return out


@router.post("/api/users")
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    if db.query(User).filter(User.username == payload.username.strip()).first():
        raise HTTPException(status_code=400, detail="Username already exists.")
    if not valid_role(payload.role):
        raise HTTPException(status_code=400, detail="Unknown role.")
    if payload.branch_id is not None:
        br = db.query(Branch).filter(Branch.id == payload.branch_id).first()
        if not br:
            raise HTTPException(status_code=400, detail="Branch not found.")
        if not br.is_active:
            raise HTTPException(status_code=400, detail="هذا الفرع موقوف. فعّله أولاً قبل إضافة موظفين له. (Branch is deactivated.)")
    # manage_staff is scoped: only the owner creates owner accounts or works across branches.
    # A non-owner manager creates staff inside his own branch only.
    branch_id = payload.branch_id
    if not is_owner(current_user):
        if payload.role in ("admin", "owner"):
            raise HTTPException(status_code=403, detail="فقط المالك يقدر ينشئ حساب مالك.")
        if branch_id is not None and branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="تقدر تنشئ موظفين في فرعك فقط.")
        branch_id = current_user.branch_id
    elif payload.role not in ("admin", "owner") and branch_id is None:
        # Owner decision: a non-admin account must always belong to a branch.
        raise HTTPException(status_code=400, detail="يجب اختيار الفرع لهذا الدور قبل إنشاء الحساب.")
    u = User(
        username=payload.username.strip(),
        password_hash=hash_password(payload.password),
        full_name_en=payload.full_name_en.strip(),
        full_name_ar=payload.full_name_ar.strip(),
        email=payload.email.strip(),
        phone=payload.phone.strip(),
        role=payload.role,
        branch_id=branch_id,
        salary=money_float(D(payload.salary)),
        shift_schedule=payload.shift_schedule,
    )
    db.add(u)
    db.flush()
    if u.salary:
        db.add(SalaryHistory(user_id=u.id, old_salary=None, new_salary=u.salary, reason="Starting salary", changed_by=current_user.id))
    log_audit(db, "USER_CREATED", "user", str(u.id), f"Created user {u.username} ({u.role}), branch {u.branch_id}, salary {u.salary or 0}", user=current_user)
    db.commit()
    return {"id": u.id, "username": u.username}


@router.get("/api/users/{user_id}/salary-history")
def salary_history(
    user_id: int,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    if not is_owner(current_user):
        raise HTTPException(status_code=403, detail="فقط المالك يقدر يشوف تاريخ المرتبات.")
    if not db.query(User.id).filter(User.id == user_id).first():
        raise HTTPException(status_code=404, detail="User not found.")
    rows = db.query(SalaryHistory).filter(SalaryHistory.user_id == user_id).order_by(SalaryHistory.id.desc()).offset(offset).limit(limit).all()
    names = {x.id: x.username for x in db.query(User).filter(User.id.in_({r.changed_by for r in rows if r.changed_by})).all()} if rows else {}
    return [
        {"id": r.id, "old_salary": r.old_salary, "new_salary": r.new_salary, "reason": r.reason or "",
         "changed_by": names.get(r.changed_by, ""), "changed_at": r.changed_at.isoformat() if r.changed_at else None}
        for r in rows
    ]


_USER_EDITABLE = ("full_name_en", "full_name_ar", "email", "phone", "role", "branch_id", "salary", "shift_schedule", "weekly_off",
                  "overtime_limit_hours", "overtime_multiplier", "is_active", "hire_date", "termination_date", "contract_type",
                  "contract_end_date", "contract_notes")


def user_etag(u: User) -> str:
    return make_etag(u, _USER_EDITABLE)


@router.put("/api/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:  # tag check and write are one step (row lock on PostgreSQL, process lock on SQLite)
        return _update_user_locked(user_id, payload, db, current_user, if_match)


def _check_user_edit_allowed(db: Session, u: User, data: dict, current_user: User) -> None:
    """Role, branch and ownership rules for editing another account; raises HTTPException."""
    if "role" in data and not valid_role(data["role"]):
        raise HTTPException(status_code=400, detail="Unknown role.")
    if "branch_id" in data and data["branch_id"] is None and not is_owner(data.get("role", u.role)):
        raise HTTPException(status_code=400, detail="يجب أن يكون لكل حساب غير المالك فرع. (A non-owner account must keep a branch.)")
    if data.get("branch_id") is not None:
        br = db.query(Branch).filter(Branch.id == data["branch_id"]).first()
        if not br:
            raise HTTPException(status_code=400, detail="Branch not found.")
        if not br.is_active and br.id != u.branch_id:
            raise HTTPException(status_code=400, detail="هذا الفرع موقوف. فعّله أولاً قبل نقل موظفين له. (Branch is deactivated.)")
    if not is_owner(current_user):
        # A non-owner manager edits only his own branch's staff: never an owner account,
        # never a promotion to owner, never a move to another branch.
        if u.branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="تقدر تعدل موظفي فرعك فقط.")
        if u.role in ("admin", "owner") or data.get("role") in ("admin", "owner"):
            raise HTTPException(status_code=403, detail="فقط المالك يقدر يعدل أو يعين حساب مالك.")
        if data.get("branch_id") is not None and data["branch_id"] != current_user.branch_id:
            raise HTTPException(status_code=403, detail="تقدر تنقل الموظف داخل فرعك فقط.")
    # Never leave the pharmacy without an active owner, and never let admins lock themselves out.
    removes_admin = u.role == "admin" and (data.get("role", "admin") != "admin" or data.get("is_active") is False)
    if removes_admin:
        other_admins = db.query(User).filter(User.role == "admin", User.is_active == True, User.id != u.id).count()
        if other_admins == 0:
            raise HTTPException(status_code=400, detail="At least one active admin is required.")
    if u.id == current_user.id and (data.get("role", u.role) != u.role or data.get("is_active") is False):
        raise HTTPException(status_code=400, detail="You cannot change your own role or deactivate yourself.")


def _check_employment_edit(u: User, data: dict, current_user: User) -> None:
    """Hire/contract fields are owner-only and their dates must be in order."""
    employment = {k: data[k] for k in EMPLOYMENT_FIELDS if k in data}
    if employment:
        if not is_owner(current_user):
            raise HTTPException(status_code=403, detail="فقط المالك يقدر يعدل بيانات التعيين والعقد.")
        hire = employment.get("hire_date", u.hire_date)
        end = employment.get("termination_date", u.termination_date)
        if hire and end and end < hire:
            raise HTTPException(status_code=400, detail="تاريخ إنهاء الخدمة لا يمكن أن يسبق تاريخ التعيين.")
        cend = employment.get("contract_end_date", u.contract_end_date)
        if hire and cend and cend < hire:
            raise HTTPException(status_code=400, detail="تاريخ انتهاء العقد لا يمكن أن يسبق تاريخ التعيين.")


def _audit_user_changes(db: Session, u: User, data: dict, current_user: User, salary_reason: str) -> list[str]:
    """Write the pay/privilege audit rows for this edit (before the values change) and return the change list."""
    watched = ("role", "branch_id", "is_active", "salary") + EMPLOYMENT_FIELDS
    changes = [f"{k}: {getattr(u, k)} -> {data[k]}" for k in watched if k in data and getattr(u, k) != data[k]]
    # Pay and privilege changes get their own audit entries (warning level) so they can be found
    # and filtered without reading every USER_UPDATED line.
    if "role" in data and data["role"] != u.role:
        log_audit(db, "USER_ROLE_CHANGED", "user", str(u.id),
                  f"{current_user.username} changed the role of {u.username}: {u.role} -> {data['role']}",
                  user=current_user, severity="warning")
    if "salary" in data and data["salary"] is not None and float(data["salary"]) != float(u.salary or 0):
        log_audit(db, "USER_SALARY_CHANGED", "user", str(u.id),
                  f"{current_user.username} changed the salary of {u.username}: {u.salary or 0} -> {data['salary']}"
                  + (f" ({salary_reason})" if salary_reason else ""),
                  user=current_user, severity="warning")
    if data.get("is_active") is not None and bool(data["is_active"]) != bool(u.is_active):
        log_audit(db, "USER_REACTIVATED" if data["is_active"] else "USER_DEACTIVATED", "user", str(u.id),
                  f"{current_user.username} {'reactivated' if data['is_active'] else 'deactivated'} {u.username} (branch {u.branch_id}): active {bool(u.is_active)} -> {bool(data['is_active'])}",
                  user=current_user, severity="warning")
    if data.get("branch_id") is not None and data["branch_id"] != u.branch_id:
        log_audit(db, "USER_BRANCH_CHANGED", "user", str(u.id),
                  f"{current_user.username} moved {u.username}: branch {u.branch_id} -> {data['branch_id']}",
                  user=current_user, severity="warning")
    return changes


def _update_user_locked(user_id, payload, db, current_user, if_match):
    u = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    if not if_match_ok(if_match, user_etag(u)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
    data = payload.model_dump(exclude_unset=True)
    _check_user_edit_allowed(db, u, data, current_user)
    _check_employment_edit(u, data, current_user)
    pwd = data.pop("password", None)
    if pwd:
        u.password_hash = hash_password(pwd)
        u.token_version = int(u.token_version or 0) + 1  # an admin reset ends the user's earlier sessions too
        u.pin_hash = ""  # and the quick-switch PIN: the person sets a new one
        u.pin_set_at = None
        log_audit(db, "PASSWORD_RESET", "user", str(u.id),
                  f"{current_user.username} reset the password for {u.username}; all sessions and the PIN were ended.",
                  user=current_user, severity="warning")
    salary_reason = (data.pop("salary_reason", None) or "").strip()
    if "salary" in data and data["salary"] is not None and not is_owner(current_user):
        raise HTTPException(status_code=403, detail="فقط المالك يقدر يغيّر المرتب.")
    if "salary" in data and data["salary"] is not None and float(data["salary"]) != float(u.salary or 0):
        db.add(SalaryHistory(user_id=u.id, old_salary=u.salary, new_salary=money_float(D(data["salary"])), reason=salary_reason, changed_by=current_user.id))
    changes = _audit_user_changes(db, u, data, current_user, salary_reason)
    if data.get("is_active") is False and u.is_active:
        # Deactivation ends every earlier token for good, so reactivating later cannot revive one.
        u.token_version = int(u.token_version or 0) + 1
    for k, v in data.items():
        setattr(u, k, v)
    detail = f"Updated user {u.username}" + (": " + "; ".join(changes) if changes else f": {', '.join(sorted(data)) or 'no field changes'}")
    log_audit(db, "USER_UPDATED", "user", str(u.id), detail, user=current_user)
    db.commit()
    return {"id": u.id, "username": u.username, "is_active": u.is_active, "etag": user_etag(u)}


@router.put("/api/users/{user_id}/permissions")
def update_user_permissions(
    user_id: int,
    payload: PermissionOverridesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Per-employee permission overrides on top of the role. Deny beats allow, allow beats the role default."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    if u.id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot change your own permissions.")
    if not is_owner(current_user) and (u.branch_id != current_user.branch_id or u.role in ("admin", "owner")):
        raise HTTPException(status_code=403, detail="تقدر تعدل صلاحيات موظفي فرعك فقط.")
    allow = sorted(set(payload.allow))
    deny = sorted(set(payload.deny))
    unknown = [k for k in allow + deny if k not in OVERRIDE_KEYS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown permission keys: {', '.join(unknown)}")
    if u.role == "admin" and "manage_staff" in deny:
        other_admins = db.query(User).filter(User.role == "admin", User.is_active == True, User.id != u.id).count()
        if other_admins == 0:
            raise HTTPException(status_code=400, detail="The only active admin must keep staff management.")
    if not is_owner(current_user):
        # Nobody hands out more than he holds himself (a branch manager must not grant finance or profit access).
        mine = permissions_for(current_user)
        for key in allow:
            held = (key[len(PAGE_PREFIX):] in mine["pages"]) if key.startswith(PAGE_PREFIX) else bool(mine.get(key))
            if not held:
                raise HTTPException(status_code=403, detail="تقدر تمنح فقط صلاحيات عندك أنت. (You can only grant permissions you hold.)")
    old_perms = f"allow={_safe_json_list(u.perm_allow)} deny={_safe_json_list(u.perm_deny)}"
    u.perm_allow = json.dumps(allow)
    u.perm_deny = json.dumps(deny)
    log_audit(
        db,
        "PERMISSIONS_UPDATED",
        "user",
        str(u.id),
        f"Permissions for {u.username}: {old_perms} -> allow={allow} deny={deny}",
        user=current_user,
    )
    db.commit()
    return {"id": u.id, "username": u.username, "perm_allow": allow, "perm_deny": deny}


def _safe_json_list(raw) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []


def _hours(a: Attendance) -> float:
    """Worked hours of one attendance record. An open record counts until now."""
    if not a.check_in:
        return 0.0
    end = a.check_out or clock.now()
    return round(max((end - a.check_in).total_seconds(), 0) / 3600, 2)


def _attendance_row(a: Attendance) -> dict:
    return {
        "id": a.id,
        "user_id": a.user_id,
        "user_name_en": a.user.full_name_en if a.user else "",
        "user_name_ar": a.user.full_name_ar if a.user else "",
        "role": a.user.role if a.user else "",
        "branch_name_en": a.branch.name_en if a.branch else "",
        "work_date": a.work_date.isoformat(),
        "check_in": a.check_in.isoformat() if a.check_in else None,
        "check_out": a.check_out.isoformat() if a.check_out else None,
        "hours": _hours(a),
        "open": bool(a.check_in and not a.check_out),
        "shift_name": a.shift_name,
        "status": a.status,
    }


AUTO_CHECKOUT_KEY = "attendance_auto_checkout"
AUTO_CHECKOUT_GRACE_KEY = "attendance_auto_checkout_grace_min"
_SCHED_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def sweep_auto_checkout(db: Session) -> int:
    """Close forgotten open attendance records at shift end (opt-in setting). Returns how many were closed."""
    enabled = db.query(SystemSetting).filter(SystemSetting.key == AUTO_CHECKOUT_KEY).first()
    if not enabled or enabled.value.strip().lower() not in ("1", "true", "yes", "on"):
        return 0
    grace_row = db.query(SystemSetting).filter(SystemSetting.key == AUTO_CHECKOUT_GRACE_KEY).first()
    try:
        grace_min = max(0, int(grace_row.value)) if grace_row else 120
    except ValueError:
        grace_min = 120
    now = clock.now()
    open_rows = (
        db.query(Attendance)
        .options(joinedload(Attendance.user))
        .filter(Attendance.check_in.isnot(None), Attendance.check_out.is_(None))
        .all()
    )
    closed = 0
    for a in open_rows:
        sched = a.user.shift_schedule if a.user else ""
        m = _SCHED_RE.search(sched or "")
        if m:
            sh, sm, eh, em = (int(x) for x in m.groups())
            end_dt = datetime.combine(a.work_date, time(eh % 24, em))
            if eh * 60 + em <= sh * 60 + sm:  # overnight shift ends the next day
                end_dt += timedelta(days=1)
        else:
            end_dt = datetime.combine(a.work_date, time(23, 59))
        if now < end_dt + timedelta(minutes=grace_min):
            continue  # still inside the shift or its grace period
        a.check_out = end_dt
        a.notes = ((a.notes + " ") if a.notes else "") + "(auto checkout)"
        log_audit(
            db,
            "ATTENDANCE_AUTO_CHECKOUT",
            "attendance",
            entity_id=str(a.id),
            details=f"Auto-closed forgotten check-in at shift end {end_dt.isoformat()}.",
            username="system",
        )
        db.add(
            Notification(
                title_en="Automatic check-out",
                title_ar="انصراف تلقائي",
                message_en=f"{a.user.full_name_en if a.user else 'A staff member'} forgot to check out on {a.work_date.isoformat()}; the day was closed automatically at shift end.",
                message_ar=f"{a.user.full_name_ar if a.user else 'موظف'} نسي يسجل الانصراف يوم {a.work_date.isoformat()}؛ اليوم اتقفل تلقائيًا في نهاية الشفت.",
                category="attendance",
                severity="warning",
                branch_id=a.branch_id,
            )
        )
        closed += 1
    if closed:
        db.commit()
    return closed


@router.get("/api/attendance")
def list_attendance(
    limit: int = Query(default=60, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sweep_auto_checkout(db)
    q = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch))
    if current_user.role != "admin":
        if current_user.role == "shift_manager" and current_user.branch_id:
            q = q.filter(Attendance.branch_id == current_user.branch_id)
        else:
            q = q.filter(Attendance.user_id == current_user.id)  # everyone else sees only his own hours
    rows = q.order_by(Attendance.work_date.desc(), Attendance.id.desc()).offset(offset).limit(limit).all()
    return [_attendance_row(a) for a in rows]


@router.get("/api/attendance/me")
def my_attendance(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """My own hours for a month (default: this month). Every role can read this, nothing else."""
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1)
    rows = (
        db.query(Attendance)
        .options(joinedload(Attendance.user), joinedload(Attendance.branch))
        .filter(Attendance.user_id == current_user.id, Attendance.work_date >= start, Attendance.work_date < end)
        .order_by(Attendance.work_date.desc(), Attendance.id.desc())
        .all()
    )
    items = [_attendance_row(a) for a in rows]
    open_now = next((i for i in items if i["open"]), None)
    return {
        "month": f"{y:04d}-{m:02d}",
        "total_hours": round(sum(i["hours"] for i in items), 2),
        "days_worked": len({i["work_date"] for i in items}),
        "checked_in_now": bool(open_now),
        "records": items,
    }


@router.post("/api/attendance/toggle")
def toggle_my_attendance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from ..sessions import shared_mode_on
    if shared_mode_on(db):
        raise HTTPException(status_code=409, detail="attendance_managed_by_sessions")
    today = clock.today()
    rec = (
        db.query(Attendance)
        .filter(Attendance.user_id == current_user.id, Attendance.work_date == today)
        .first()
    )
    now = clock.now()
    if not rec:
        branch_id = current_user.branch_id
        if not branch_id:
            row = db.query(Branch.id).first()
            if not row:
                raise HTTPException(status_code=400, detail="No branch exists yet. Ask the owner to create a branch first.")
            branch_id = row[0]
        rec = Attendance(
            user_id=current_user.id,
            branch_id=branch_id,
            work_date=today,
            check_in=now,
            shift_name="Active Shift",
            status="present",
        )
        db.add(rec)
        action = "checked_in"
    elif not rec.check_out:
        rec.check_out = now
        action = "checked_out"
    else:
        rec.check_out = None
        action = "reopened"
    log_audit(db, f"ATTENDANCE_{action.upper()}", "user", str(current_user.id),
              f"{current_user.username} {action} at {now:%H:%M}", user=current_user)
    db.commit()
    return {"action": action, "timestamp": now.isoformat()}


@router.put("/api/attendance/{attendance_id}")
def correct_attendance(
    attendance_id: int,
    payload: AttendanceCorrection,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Fix a recorded attendance row (e.g. a forgotten checkout). Every correction is audit logged."""
    a = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch)).filter(Attendance.id == attendance_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    if (a.source or "manual") == "session":
        # Session rows are rebuilt from work_sessions by sync_attendance; editing them here
        # would be overwritten. Correct the session itself instead.
        raise HTTPException(status_code=409, detail="attendance_managed_by_sessions: this row is mirrored from a work session. Correct the session instead (POST /api/sessions/{id}/correct).")
    if current_user.role != "admin" and a.branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="You can only correct attendance in your own branch.")
    if a.source == "session":
        raise HTTPException(status_code=409, detail="session_row_use_sessions_correct")
    def _naive_utc(v: Optional[datetime]) -> Optional[datetime]:
        # The browser sends ISO strings with a timezone; stored values are naive local time.
        if v is not None and v.tzinfo is not None:
            return v.astimezone(timezone.utc).replace(tzinfo=None)
        return v

    new_in = _naive_utc(payload.check_in) if payload.check_in is not None else a.check_in
    new_out = _naive_utc(payload.check_out) if payload.check_out is not None else a.check_out
    if new_in is None:
        raise HTTPException(status_code=400, detail="A check-in time is required.")
    now = clock.now()
    if new_in > now or (new_out and new_out > now + timedelta(minutes=5)):
        raise HTTPException(status_code=400, detail="Attendance times cannot be in the future.")
    if new_out and new_out <= new_in:
        raise HTTPException(status_code=400, detail="Check-out must be after check-in.")
    day_start = datetime.combine(a.work_date, datetime.min.time())
    if not (day_start - timedelta(hours=12) <= new_in <= day_start + timedelta(hours=36)):
        raise HTTPException(status_code=400, detail="Times must belong to the record's day (night shifts may end the next morning).")
    if new_out and new_out > day_start + timedelta(hours=36):
        raise HTTPException(status_code=400, detail="Times must belong to the record's day (night shifts may end the next morning).")
    old = f"{a.check_in} -> {a.check_out}"
    a.check_in, a.check_out = new_in, new_out
    log_audit(db, "ATTENDANCE_CORRECTED", "attendance", str(a.id), f"user {a.user_id} {a.work_date}: {old} -> {new_in} -> {new_out}", user=current_user)
    db.commit()
    return _attendance_row(a)


# =========================
# 11. REPORTS & ANALYTICS (PDF + EXCEL)
# =========================
@router.get("/api/reports/employee-sales")
def employee_sales_report(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Per-employee sales report: invoices, net sales, discounts and refunds for a period."""
    start, end = _period(30, date_from, date_to)
    q = db.query(Sale).filter(
        Sale.created_at >= datetime.combine(start, datetime.min.time()),
        Sale.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
    )
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if user_id:
        q = q.filter(Sale.cashier_id == user_id)
    sales = q.all()

    rows: dict = {}
    for s in sales:
        r = rows.setdefault(
            s.cashier_id,
            {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"), "refunds_count": 0, "refunds_total": Decimal("0")},
        )
        if s.status == "completed":
            r["transactions"] += 1
            r["total"] += D(s.total_amount)
            r["discounts"] += D(s.discount_amount)
        elif s.status == "refunded":
            r["refunds_count"] += 1
            r["refunds_total"] += D(s.total_amount)

    # partial returns on invoices that are still open count as refunds too
    open_ids = {s.id: s.cashier_id for s in sales if s.status == "completed"}
    if open_ids:
        for ret in db.query(SaleReturn).filter(SaleReturn.sale_id.in_(list(open_ids))).all():
            r = rows[open_ids[ret.sale_id]]
            r["refunds_count"] += 1
            r["refunds_total"] += D(ret.refund_amount)

    # return invoices without an old sale count for the employee who made them
    loose = db.query(SaleReturn).filter(
        SaleReturn.sale_id.is_(None),
        SaleReturn.created_at >= datetime.combine(start, datetime.min.time()),
        SaleReturn.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
    )
    if branch_id:
        loose = loose.filter(SaleReturn.branch_id == branch_id)
    if user_id:
        loose = loose.filter(SaleReturn.user_id == user_id)
    for ret in loose.all():
        r = rows.setdefault(
            ret.user_id,
            {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"), "refunds_count": 0, "refunds_total": Decimal("0")},
        )
        r["refunds_count"] += 1
        r["refunds_total"] += D(ret.refund_amount)

    users = {u.id: u for u in db.query(User).options(joinedload(User.branch)).filter(User.id.in_(rows.keys())).all()} if rows else {}
    employees = []
    for uid, r in rows.items():
        u = users.get(uid)
        employees.append(
            {
                "user_id": uid,
                "name_en": u.full_name_en if u else "",
                "name_ar": u.full_name_ar if u else "",
                "role": u.role if u else "",
                "branch_name_en": u.branch.name_en if u and u.branch else "",
                "branch_name_ar": u.branch.name_ar if u and u.branch else "",
                "transactions": r["transactions"],
                "total": money_float(r["total"]),
                "discounts": money_float(r["discounts"]),
                "refunds_count": r["refunds_count"],
                "refunds_total": money_float(r["refunds_total"]),
                "avg_ticket": money_float(r["total"] / D(r["transactions"])) if r["transactions"] else 0.0,
            }
        )
    employees.sort(key=lambda e: e["total"], reverse=True)
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "branch_id": branch_id,
        "employees": employees,
        "totals": {
            "transactions": sum(e["transactions"] for e in employees),
            "total": money_float(sum((D(e["total"]) for e in employees), Decimal("0"))),
            "discounts": money_float(sum((D(e["discounts"]) for e in employees), Decimal("0"))),
            "refunds_count": sum(e["refunds_count"] for e in employees),
            "refunds_total": money_float(sum((D(e["refunds_total"]) for e in employees), Decimal("0"))),
        },
    }


def _pct_change(current: Decimal, previous: Decimal) -> Optional[float]:
    """Percent change vs the previous period, or None when the previous period is zero."""
    if previous == 0:
        return None
    return float(((current - previous) / abs(previous) * Decimal("100")).quantize(Decimal("0.1")))


def _sales_totals(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= start, Sale.created_at < end)
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    sales = q.all()
    total = sum((D(s.total_amount) for s in sales), Decimal("0"))
    profit = sum((D(s.total_amount) - D(s.total_cost) for s in sales), Decimal("0"))
    return {"sales": total, "profit": profit, "count": len(sales)}


@router.get("/api/reports/analytics")
def reports_analytics(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Sales analytics. Without dates it covers all time. With dates it covers that period,
    compares it with the previous period of the same length and returns a daily series."""
    has_period = date_from is not None or date_to is not None
    period_start = period_end = None
    if has_period:
        d_start, d_end = _period(30, date_from, date_to)
        period_start = datetime.combine(d_start, datetime.min.time())
        period_end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())

    def in_period(q):
        if period_start is not None:
            q = q.filter(Sale.created_at >= period_start, Sale.created_at < period_end)
        return q

    sales_q = in_period(db.query(Sale).filter(Sale.status == "completed"))
    if branch_id:
        sales_q = sales_q.filter(Sale.branch_id == branch_id)
    # Only the three columns the totals and the daily series need: loading whole Sale rows made
    # the all-time report hydrate every sale as an ORM object (seconds at 200k sales).
    sales = sales_q.with_entities(Sale.total_amount, Sale.total_cost, Sale.created_at).all()

    med_perf_q = in_period(
        db.query(
            SaleItem.medicine_id,
            SaleItem.medicine_name_en,
            SaleItem.medicine_name_ar,
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", SaleItem.quantity), else_=0)).label("box_qty"),
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", 0), else_=SaleItem.quantity)).label("loose_qty"),
            func.sum(SaleItem.line_total).label("revenue"),
            func.sum(SaleItem.line_total - SaleItem.unit_cost * SaleItem.quantity).label("profit"),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed")
    )
    if branch_id:
        med_perf_q = med_perf_q.filter(Sale.branch_id == branch_id)

    # Units are counted in the smallest sellable unit: a tablet when the medicine can be split, otherwise a box.
    # Loose sales (strip/tablet) are stored in tablets, box sales in boxes, so boxes are converted with tablets per box.
    tpb_by_med = {
        mid: max(1, spb or 1) * max(1, tps or 1)
        for mid, spb, tps in db.query(Medicine.id, Medicine.strips_per_box, Medicine.tablets_per_strip).all()
    }

    def smallest_units(medicine_id, box_qty, loose_qty) -> tuple[int, str]:
        tpb = tpb_by_med.get(medicine_id, 1)
        if tpb > 1:
            return int(box_qty or 0) * tpb + int(loose_qty or 0), "tablet"
        return int(box_qty or 0) + int(loose_qty or 0), "box"

    med_rows = []
    for r in med_perf_q.group_by(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar).all():
        units, unit_label = smallest_units(r.medicine_id, r.box_qty, r.loose_qty)
        med_rows.append({
            "medicine_id": r.medicine_id,
            "name_en": r.medicine_name_en,
            "name_ar": r.medicine_name_ar,
            "units_sold": units,
            "unit": unit_label,
            "revenue": money_float(D(r.revenue or 0)),
            "profit": money_float(D(r.profit or 0)),
        })

    most_sold = sorted(med_rows, key=lambda x: x["units_sold"], reverse=True)[:8]
    least_sold = sorted(med_rows, key=lambda x: x["units_sold"])[:8]
    highest_profit = sorted(med_rows, key=lambda x: x["profit"], reverse=True)[:8]

    emp_q = in_period(
        db.query(
            User.full_name_en,
            User.full_name_ar,
            User.role,
            func.count(Sale.id).label("tx_count"),
            func.coalesce(func.sum(Sale.total_amount), 0.0).label("revenue"),
        )
        .join(Sale, Sale.cashier_id == User.id)
        .filter(Sale.status == "completed")
    )
    if branch_id:
        emp_q = emp_q.filter(Sale.branch_id == branch_id)
    employee_perf = [
        {
            "name_en": r.full_name_en,
            "name_ar": r.full_name_ar,
            "role": r.role,
            "transactions": int(r.tx_count or 0),
            "revenue": money_float(D(r.revenue or 0)),
        }
        for r in emp_q.group_by(User.id).order_by(func.sum(Sale.total_amount).desc()).all()
    ]

    cat_q = in_period(
        db.query(
            Medicine.category,
            func.sum(SaleItem.line_total).label("revenue"),
            func.sum(
                case(
                    (func.coalesce(SaleItem.unit, "box") == "box",
                     SaleItem.quantity * func.coalesce(func.nullif(Medicine.strips_per_box, 0), 1) * func.coalesce(func.nullif(Medicine.tablets_per_strip, 0), 1)),
                    else_=SaleItem.quantity,
                )
            ).label("units"),
            func.sum(SaleItem.line_total - SaleItem.unit_cost * SaleItem.quantity).label("profit"),
        )
        .join(SaleItem, SaleItem.medicine_id == Medicine.id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed")
    )
    if branch_id:
        cat_q = cat_q.filter(Sale.branch_id == branch_id)
    categories = [
        {
            "category": r.category,
            "revenue": money_float(D(r.revenue or 0)),
            "units": int(r.units or 0),
            "profit": money_float(D(r.profit or 0)),
        }
        for r in cat_q.group_by(Medicine.category).order_by(func.sum(SaleItem.line_total).desc()).all()
    ]

    total_sales_dec = sum((D(s.total_amount) for s in sales), Decimal("0"))
    total_profit_dec = sum((D(s.total_amount) - D(s.total_cost) for s in sales), Decimal("0"))

    result = {
        "summary": {
            "total_sales": money_float(total_sales_dec),
            "total_profit": money_float(total_profit_dec),
            "total_transactions": len(sales),
            "avg_ticket": money_float(total_sales_dec / D(len(sales))) if sales else 0.0,
        },
        "most_sold": most_sold,
        "least_sold": least_sold,
        "highest_profit": highest_profit,
        "employee_performance": employee_perf,
        "category_breakdown": categories,
    }

    if has_period:
        days = (d_end - d_start).days + 1
        prev_start = period_start - timedelta(days=days)
        prev = _sales_totals(db, prev_start, period_start, branch_id)
        daily: dict[date, dict] = {}
        for i in range(days):
            daily[d_start + timedelta(days=i)] = {"sales": Decimal("0"), "profit": Decimal("0"), "invoices": 0}
        for s in sales:
            row = daily.get(s.created_at.date())
            if row is not None:
                row["sales"] += D(s.total_amount)
                row["profit"] += D(s.total_amount) - D(s.total_cost)
                row["invoices"] += 1
        prev_avg = prev["sales"] / D(prev["count"]) if prev["count"] else Decimal("0")
        cur_avg = total_sales_dec / D(len(sales)) if sales else Decimal("0")
        result["period"] = {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days}
        result["previous_period"] = {
            "date_from": (d_start - timedelta(days=days)).isoformat(),
            "date_to": (d_start - timedelta(days=1)).isoformat(),
            "total_sales": money_float(prev["sales"]),
            "total_profit": money_float(prev["profit"]),
            "total_transactions": prev["count"],
            "avg_ticket": money_float(prev_avg),
        }
        result["change_pct"] = {
            "total_sales": _pct_change(total_sales_dec, prev["sales"]),
            "total_profit": _pct_change(total_profit_dec, prev["profit"]),
            "total_transactions": _pct_change(D(len(sales)), D(prev["count"])),
            "avg_ticket": _pct_change(cur_avg, prev_avg),
        }
        result["daily"] = [
            {
                "date": d.isoformat(),
                "sales": money_float(v["sales"]),
                "profit": money_float(v["profit"]),
                "invoices": v["invoices"],
            }
            for d, v in daily.items()
        ]

    if not can_see_profit(current_user):
        # Profit is for the owner only. Sales and quantities stay visible.
        result["summary"].pop("total_profit", None)
        result["highest_profit"] = []
        result["most_sold"] = [{k: v for k, v in r.items() if k != "profit"} for r in most_sold]
        result["least_sold"] = [{k: v for k, v in r.items() if k != "profit"} for r in least_sold]
        result["category_breakdown"] = [{k: v for k, v in r.items() if k != "profit"} for r in categories]
        if has_period:
            result["previous_period"].pop("total_profit", None)
            result["change_pct"].pop("total_profit", None)
            result["daily"] = [{k: v for k, v in r.items() if k != "profit"} for r in result["daily"]]
    return result


_AR_HEADERS = {
    "Type": "النوع", "Severity": "الأهمية", "Title": "العنوان", "Message": "الرسالة", "Read": "مقروء",
    "Invoice": "الفاتورة", "Date": "التاريخ", "Cashier": "الكاشير", "Payment": "الدفع",
    "Total (EGP)": "الإجمالي (ج.م)", "Profit (EGP)": "الربح (ج.م)", "Status": "الحالة",
    "Medicine": "الدواء", "Branch": "الفرع", "Batch": "التشغيلة", "Expiry": "الصلاحية",
    "Qty": "الكمية", "Cost (EGP)": "التكلفة (ج.م)", "Total Cost (EGP)": "إجمالي التكلفة (ج.م)",
    "Barcode": "الباركود", "Category": "التصنيف", "Available Qty": "الكمية المتاحة",
    "Min Stock": "حد الطلب", "Purchase Price": "سعر الشراء (ج.م)",
    "Expiry Date": "تاريخ الصلاحية", "Days Left": "الأيام المتبقية", "Cost Value (EGP)": "قيمة التكلفة (ج.م)",
    "Description": "الوصف", "Method": "الطريقة", "Amount (EGP)": "المبلغ (ج.م)",
    "PO Number": "رقم الأمر", "Order Date": "تاريخ الأمر", "Supplier": "المورد",
    "Paid (EGP)": "المدفوع (ج.م)", "Remaining (EGP)": "المتبقي (ج.م)",
    "Employee": "الموظف", "Schedule": "الجدول", "Day Off": "الإجازة الأسبوعية", "Days": "الأيام", "Hours": "الساعات",
    "Late (min)": "التأخير (د)", "Early Leave (min)": "انصراف مبكر (د)", "Overtime (min)": "إضافي (د)",
    "Leave (days)": "إجازات (أيام)", "Absent (days)": "غياب (أيام)", "Missing Checkout": "بدون انصراف",
    "Session Hours": "ساعات الجلسات", "Manual Hours": "ساعات الحضور اليدوي", "Forgotten Logouts": "خروج منسي",
    "Rota Scheduled (h)": "مجدول (ساعة)", "Rota Diff (h)": "الفرق (ساعة)", "Rota Late (days)": "أيام التأخير", "Rota Absent (days)": "أيام الغياب",
    "Invoices": "الفواتير", "Sales (EGP)": "المبيعات (ج.م)", "Margin %": "هامش الربح %",
    "Payment Terms": "شروط الدفع", "Not due (EGP)": "غير مستحق (ج.م)", "1-30 days (EGP)": "1-30 يوم (ج.م)",
    "31-60 days (EGP)": "31-60 يوم (ج.م)", "61-90 days (EGP)": "61-90 يوم (ج.م)", "90+ days (EGP)": "أكثر من 90 يوم (ج.م)",
    "Total Due (EGP)": "إجمالي المستحق (ج.م)",
    "Contact": "المسؤول", "Phone": "الهاتف", "Payment Terms": "شروط الدفع", "Balance Due (EGP)": "المستحق (ج.م)",
}
_AR_TITLES = {
    "sales": "تقرير المبيعات والأرباح", "inventory": "تقييم المخزون", "low_stock": "تقرير النواقص",
    "expired": "المنتهي وقريب الصلاحية", "financial": "التقرير المالي والمصروفات",
    "suppliers": "تقرير الموردين", "purchases": "تقرير أوامر الشراء", "attendance": "تقرير الحضور للرواتب", "daily_profit": "المبيعات والربح يوم بيوم", "payables_aging": "أعمار مستحقات الموردين", "notifications": "سجل التنبيهات",
}
_AR_NOTIF_CATEGORY = {"low_stock": "نواقص", "expiry": "الصلاحية", "payables_overdue": "مستحقات الموردين", "shift_difference": "درج الشيفت", "security": "الأمان", "system": "النظام", "backup": "النسخ الاحتياطي", "purchase": "المشتريات"}
_AR_SEVERITY = {"info": "معلومة", "warning": "تحذير", "critical": "حرج"}
_AR_VALUES = {
    "cash": "نقدي", "card": "بطاقة", "instapay": "إنستاباي", "credit": "آجل", "wallet": "محفظة", "insurance": "تأمين", "bank_transfer": "تحويل بنكي",
    "completed": "مكتملة", "refunded": "مرتجعة", "pending": "قيد الانتظار", "partial": "جزئي",
    "received": "تم الاستلام", "cancelled": "ملغاة", "No records found": "لا توجد بيانات",
}


@router.get("/api/reports/branch-comparison")
def branch_comparison(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Sales, profit and invoices per branch for a period, with the change against the previous
    period of the same length. Owner only (it compares branches)."""
    d_start, d_end = _period(30, date_from, date_to)
    days = (d_end - d_start).days + 1
    start = datetime.combine(d_start, datetime.min.time())
    end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    prev_start = start - timedelta(days=days)

    def totals(lo: datetime, hi: datetime) -> dict:
        out: dict[int, dict] = {}
        for s_ in db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= lo, Sale.created_at < hi).all():
            t = out.setdefault(s_.branch_id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
            t["sales"] += D(s_.total_amount)
            t["profit"] += D(s_.total_amount) - D(s_.total_cost)
            t["count"] += 1
        return out

    cur, prev = totals(start, end), totals(prev_start, start)
    show_profit = can_see_profit(current_user)
    rows = []
    for b in db.query(Branch).order_by(Branch.id).all():
        c = cur.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        p = prev.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        row = {
            "branch_id": b.id,
            "name_en": b.name_en,
            "name_ar": b.name_ar,
            "total_sales": money_float(c["sales"]),
            "invoices": c["count"],
            "avg_ticket": money_float(c["sales"] / D(c["count"])) if c["count"] else 0.0,
            "previous_sales": money_float(p["sales"]),
            "sales_change_pct": _pct_change(c["sales"], p["sales"]),
        }
        if show_profit:
            row["total_profit"] = money_float(c["profit"])
            row["margin_pct"] = float((c["profit"] / c["sales"] * D(100)).quantize(Decimal("0.1"))) if c["sales"] else 0.0
            row["profit_change_pct"] = _pct_change(c["profit"], p["profit"])
        rows.append(row)
    total_sales = sum((D(r["total_sales"]) for r in rows), Decimal("0"))
    for r in rows:
        r["share_pct"] = float((D(r["total_sales"]) / total_sales * D(100)).quantize(Decimal("0.1"))) if total_sales else 0.0
    rows.sort(key=lambda r: r["total_sales"], reverse=True)
    return {
        "period": {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days},
        "branches": rows,
        "totals": {
            "total_sales": money_float(total_sales),
            "invoices": sum(r["invoices"] for r in rows),
            **({"total_profit": money_float(sum((D(r["total_profit"]) for r in rows), Decimal("0")))} if show_profit else {}),
        },
    }


@router.get("/api/reports/expiry-by-branch")
def expiry_by_branch(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cost value of expired and soon-to-expire stock per branch. The window follows the
    near_expiry_days setting. Cost data, so owner and inventory manager only."""
    if not effective_roles(current_user) & {"admin", "inventory_manager"}:
        raise HTTPException(status_code=403, detail="Permission denied.")
    today = date.today()
    row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        near_days = max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (TypeError, ValueError):
        near_days = 60
    zero = lambda: {"expired_value": Decimal("0"), "near_value": Decimal("0"), "expired_batches": 0, "near_batches": 0}  # noqa: E731
    per: dict[int, dict] = {}
    batches = (
        db.query(MedicineBatch)
        .filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= today + timedelta(days=near_days))
        .all()
    )
    for b in batches:
        t = per.setdefault(b.branch_id, zero())
        v = D(b.quantity) * D(b.purchase_price)
        if b.expiry_date <= today:
            t["expired_value"] += v
            t["expired_batches"] += 1
        else:
            t["near_value"] += v
            t["near_batches"] += 1
    rows = []
    for br in db.query(Branch).order_by(Branch.id).all():
        if not in_own_branch(current_user, br.id):
            continue  # an inventory manager sees his own branch only; the owner sees all
        t = per.get(br.id, zero())
        rows.append({
            "branch_id": br.id, "name_en": br.name_en, "name_ar": br.name_ar,
            "expired_value": money_float(t["expired_value"]), "near_value": money_float(t["near_value"]),
            "total_at_risk": money_float(t["expired_value"] + t["near_value"]),
            "expired_batches": t["expired_batches"], "near_batches": t["near_batches"],
        })
    rows.sort(key=lambda r: r["total_at_risk"], reverse=True)
    return {
        "near_expiry_days": near_days,
        "branches": rows,
        "totals": {
            "expired_value": money_float(sum((D(r["expired_value"]) for r in rows), Decimal("0"))),
            "near_value": money_float(sum((D(r["near_value"]) for r in rows), Decimal("0"))),
            "total_at_risk": money_float(sum((D(r["total_at_risk"]) for r in rows), Decimal("0"))),
        },
    }



def _rota_cells(e: dict) -> list[str]:
    """Rota columns of the attendance export (owner only); "-" for an employee with no rota slots."""
    if e.get("rota_scheduled_hours") is None:
        return ["-", "-", "-", "-"]
    return [f"{e['rota_scheduled_hours']:.2f}", f"{e['rota_difference']:+.2f}", str(e["rota_late_count"]), str(e["rota_absent_count"])]

@router.get("/api/reports/export")
def export_report(
    report_type: str = Query(pattern="^(sales|inventory|low_stock|expired|financial|suppliers|purchases|attendance|daily_profit|payables_aging|notifications)$"),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    branch_id: Optional[int] = Query(default=None),
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    if report_type == "notifications":
        pass  # the log is scoped per user (role, branch, muted types) by visible_notifications below
    elif report_type == "attendance":
        # the payroll sheet follows the attendance report's own permission (owner, shift manager, overrides)
        if not permissions_for(current_user).get("view_staff"):
            raise HTTPException(status_code=403, detail="Permission denied. Required permission: view_staff")
    elif not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise HTTPException(status_code=403, detail="Permission denied.")
    if report_type in ("financial", "daily_profit") and not can_see_profit(current_user):
        raise HTTPException(status_code=403, detail="This report is for the owner only.")
    if report_type == "payables_aging" and not effective_roles(current_user) & {"admin"}:  # owner-only: supplier money
        raise HTTPException(status_code=403, detail="Permission denied.")
    ar = lang == "ar"
    today = clock.today()

    def nm(obj, en_attr="name_en", ar_attr="name_ar") -> str:
        if obj is None:
            return ""
        return (getattr(obj, ar_attr, "") or getattr(obj, en_attr, "") or "") if ar else (getattr(obj, en_attr, "") or "")

    def val(x) -> str:
        return _AR_VALUES.get(x, x) if ar else x

    money_cols: list[int] = []
    text_cols: list[int] = []

    att_title = ""
    if report_type == "attendance":
        from .attendance_report import build_report
        rep = build_report(db, current_user, month, branch_id, grace=10)
        att_title = rep["month"]
        headers = ["Employee", "Schedule", "Day Off", "Days", "Hours", "Late (min)", "Early Leave (min)", "Overtime (min)", "Leave (days)", "Absent (days)", "Missing Checkout", "Session Hours", "Manual Hours", "Forgotten Logouts"]
        text_cols = [1, 2, 10]
        emps = rep["employees"]
        with_rota = bool(emps) and "rota_difference" in emps[0]  # owner only
        if with_rota:
            headers += ["Rota Scheduled (h)", "Rota Diff (h)", "Rota Late (days)", "Rota Absent (days)"]
        rows = [
            [
                (e["name_ar"] or e["name_en"]) if ar else e["name_en"],
                e["schedule"] if e["schedule_known"] else ("غير محدد" if ar else "not set"),
                e["weekly_off"],
                str(e["days_worked"]),
                f"{e['hours']:.2f}",
                str(e["late_minutes"]),
                str(e["early_leave_minutes"]),
                str(e["overtime_minutes"]),
                str(e["leave_count"]),
                str(e["absent_count"]) if e["schedule_known"] else "-",
                ",".join(e["unclosed_days"]) if e["unclosed_days"] else "-",
                f"{e['session_hours']:.2f}",
                f"{e['manual_hours']:.2f}",
                str(e["needs_review_count"]),
            ] + (_rota_cells(e) if with_rota else [])
            for e in emps
        ]
        if emps:
            rows.append([
                "الإجمالي" if ar else "TOTAL", "", "",
                str(sum(e["days_worked"] for e in emps)),
                f"{sum(e['hours'] for e in emps):.2f}",
                str(sum(e["late_minutes"] for e in emps)),
                str(sum(e["early_leave_minutes"] for e in emps)),
                str(sum(e["overtime_minutes"] for e in emps)),
                str(sum(e["leave_count"] for e in emps)),
                str(sum(e["absent_count"] for e in emps)),
                "",
                f"{sum(e['session_hours'] for e in emps):.2f}",
                f"{sum(e['manual_hours'] for e in emps):.2f}",
                str(sum(e["needs_review_count"] for e in emps)),
            ] + ([f"{sum(e['rota_scheduled_hours'] or 0 for e in emps):.2f}", f"{sum(e['rota_difference'] or 0 for e in emps):+.2f}",
                  str(sum(e['rota_late_count'] or 0 for e in emps)), str(sum(e['rota_absent_count'] or 0 for e in emps))] if with_rota else []))
    elif report_type == "notifications":
        d_start, d_end = _period(30, date_from, date_to)
        att_title = f"{d_start.isoformat()} {'إلى' if ar else 'to'} {d_end.isoformat()}"
        nq = (
            _visible_notifications(db, current_user, branch_id)
            .filter(
                Notification.created_at >= datetime.combine(d_start, datetime.min.time()),
                Notification.created_at < datetime.combine(d_end + timedelta(days=1), datetime.min.time()),
            )
            .order_by(Notification.created_at.desc(), Notification.id.desc())
        )
        headers = ["Date", "Type", "Severity", "Title", "Message", "Read"]
        text_cols = [0, 1, 2, 3, 4, 5]
        rows = [
            [
                n.created_at.strftime("%Y-%m-%d %H:%M"),
                _AR_NOTIF_CATEGORY.get(n.category, n.category) if ar else n.category,
                _AR_SEVERITY.get(n.severity, n.severity) if ar else n.severity,
                (n.title_ar or n.title_en) if ar else n.title_en,
                (n.message_ar or n.message_en) if ar else n.message_en,
                ("نعم" if n.is_read else "لا") if ar else ("Yes" if n.is_read else "No"),
            ]
            for n in nq.limit(1000).all()
        ]
    elif report_type == "daily_profit":
        d_start, d_end = _period(30, date_from, date_to)
        att_title = f"{d_start.isoformat()} {'إلى' if ar else 'to'} {d_end.isoformat()}"
        q = db.query(Sale).filter(
            Sale.status == "completed",
            Sale.created_at >= datetime.combine(d_start, datetime.min.time()),
            Sale.created_at < datetime.combine(d_end + timedelta(days=1), datetime.min.time()),
        )
        if branch_id:
            q = q.filter(Sale.branch_id == branch_id)
        per_day: dict[date, dict] = {}
        for i in range((d_end - d_start).days + 1):
            per_day[d_start + timedelta(days=i)] = {"sales": Decimal("0"), "profit": Decimal("0"), "n": 0}
        for s_ in q.all():
            r_ = per_day[s_.created_at.date()]
            r_["sales"] += D(s_.total_amount)
            r_["profit"] += D(s_.total_amount) - D(s_.total_cost)
            r_["n"] += 1
        headers = ["Date", "Invoices", "Sales (EGP)", "Profit (EGP)", "Margin %"]
        money_cols, text_cols = [2, 3], [0]
        rows = [
            [
                d.isoformat(),
                str(v["n"]),
                f"{money_float(v['sales']):.2f}",
                f"{money_float(v['profit']):.2f}",
                f"{(v['profit'] / v['sales'] * D(100)).quantize(Decimal('0.1')) if v['sales'] else Decimal('0.0')}",
            ]
            for d, v in per_day.items()
        ]
        tot_s = sum((v["sales"] for v in per_day.values()), Decimal("0"))
        tot_p = sum((v["profit"] for v in per_day.values()), Decimal("0"))
        rows.append([
            "الإجمالي" if ar else "TOTAL",
            str(sum(v["n"] for v in per_day.values())),
            f"{money_float(tot_s):.2f}",
            f"{money_float(tot_p):.2f}",
            f"{(tot_p / tot_s * D(100)).quantize(Decimal('0.1')) if tot_s else Decimal('0.0')}",
        ])
    elif report_type == "payables_aging":
        from .operations import _payables_aging

        headers = ["Supplier", "Payment Terms", "Not due (EGP)", "1-30 days (EGP)", "31-60 days (EGP)", "61-90 days (EGP)", "90+ days (EGP)", "Total Due (EGP)"]
        money_cols, text_cols = [2, 3, 4, 5, 6, 7], [1]
        aging = _payables_aging(db)
        rows = [
            [
                (a["name_ar"] or a["name_en"]) if ar else a["name_en"],
                a["payment_terms"],
                f"{a['buckets']['current']:.2f}",
                f"{a['buckets']['1-30']:.2f}",
                f"{a['buckets']['31-60']:.2f}",
                f"{a['buckets']['61-90']:.2f}",
                f"{a['buckets']['90+']:.2f}",
                f"{a['balance_due']:.2f}",
            ]
            for a in aging
        ]
        if aging:
            totals = [sum((D(a["buckets"][k]) for a in aging), Decimal("0")) for k in ("current", "1-30", "31-60", "61-90", "90+")]
            rows.append(["الإجمالي" if ar else "TOTAL", ""] + [f"{money_float(t):.2f}" for t in totals]
                        + [f"{money_float(sum((D(a['balance_due']) for a in aging), Decimal('0'))):.2f}"])
    elif report_type == "sales":
        q = db.query(Sale).options(joinedload(Sale.cashier)).filter(Sale.status == "completed").order_by(Sale.created_at.desc())
        if branch_id:
            q = q.filter(Sale.branch_id == branch_id)
        if date_from or date_to:
            s_start, s_end = _period(30, date_from, date_to) if (date_from and date_to) else (
                date_from or date.min, date_to or date.today())
            if s_start > s_end:
                raise HTTPException(status_code=400, detail="date_from must be before date_to")
            q = q.filter(Sale.created_at >= datetime.combine(s_start, datetime.min.time()),
                         Sale.created_at < datetime.combine(s_end + timedelta(days=1), datetime.min.time()))
            att_title = f"{s_start.isoformat()} {'إلى' if ar else 'to'} {s_end.isoformat()}"
        headers = ["Invoice", "Date", "Cashier", "Payment", "Total (EGP)", "Profit (EGP)", "Status"]
        money_cols, text_cols = [4, 5], [0, 1]
        rows = [
            [
                s.invoice_number,
                s.created_at.strftime("%Y-%m-%d %H:%M"),
                nm(s.cashier, "full_name_en", "full_name_ar"),
                val(s.payment_method),
                f"{s.total_amount:.2f}",
                f"{money_float(D(s.total_amount) - D(s.total_cost)):.2f}",
                val(s.status),
            ]
            for s in q.limit(SALES_EXPORT_CAP).all()
        ]
        # totals cover every matching sale, not only the rows listed, so they equal the on-screen figures
        tot_n, tot_amt, tot_cost = q.order_by(None).with_entities(
            func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0), func.coalesce(func.sum(Sale.total_cost), 0.0)).one()
        if tot_n:
            rows.append(["TOTAL" if not ar else "الإجمالي", f"{tot_n} " + ("فاتورة" if ar else "invoices"), "", "",
                         f"{money_float(D(tot_amt)):.2f}", f"{money_float(D(tot_amt) - D(tot_cost)):.2f}", ""])
            if tot_n > SALES_EXPORT_CAP:
                rows.append([f"Showing the latest {SALES_EXPORT_CAP} of {tot_n} invoices; the total covers all of them" if not ar
                             else f"معروض آخر {SALES_EXPORT_CAP} من {tot_n} فاتورة، والإجمالي يشمل الكل", "", "", "", "", "", ""])
        if not can_see_profit(current_user):
            headers = headers[:5] + headers[6:]
            rows = [r[:5] + r[6:] for r in rows]
            money_cols, text_cols = [4], [0, 1]  # without the Profit column the old index 5 would hit Status
    elif report_type == "inventory":
        q = db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch))
        if branch_id:
            q = q.filter(MedicineBatch.branch_id == branch_id)
        headers = ["Medicine", "Branch", "Batch", "Expiry", "Qty", "Cost (EGP)", "Total Cost (EGP)"]
        money_cols, text_cols = [5, 6], [2, 3]
        rows = [
            [
                nm(b.medicine),
                nm(b.branch),
                b.batch_number,
                b.expiry_date.isoformat(),
                str(b.quantity),
                f"{b.purchase_price:.2f}",
                f"{money_float(D(b.quantity) * D(b.purchase_price)):.2f}",
            ]
            for b in q.all()
            if b.quantity > 0
        ]
        if not can_see_profit(current_user):
            headers = headers[:5]
            rows = [r[:5] for r in rows]
            money_cols, text_cols = [], [2, 3]
    elif report_type == "low_stock":
        meds = db.query(Medicine).options(joinedload(Medicine.batches)).filter(Medicine.is_active == True).all()
        headers = ["Barcode", "Medicine", "Category", "Available Qty", "Min Stock", "Purchase Price"]
        money_cols, text_cols = [5], [0]
        rows = []
        for m in meds:
            avail = sum(
                b.quantity
                for b in m.batches
                if (not branch_id or b.branch_id == branch_id) and b.status == "active" and b.expiry_date > today
            )
            if avail <= m.min_stock:
                rows.append([m.barcode, nm(m), m.category, str(avail), str(m.min_stock), f"{m.purchase_price:.2f}"])
        if not can_see_profit(current_user):
            headers = headers[:5]
            rows = [r[:5] for r in rows]
            money_cols, text_cols = [], [0]
    elif report_type == "expired":
        q = db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch)).filter(
            MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= today + timedelta(days=60)
        )
        if branch_id:
            q = q.filter(MedicineBatch.branch_id == branch_id)
        headers = ["Medicine", "Branch", "Batch", "Expiry Date", "Days Left", "Qty", "Cost Value (EGP)"]
        money_cols, text_cols = [6], [2, 3]
        rows = [
            [
                nm(b.medicine),
                nm(b.branch),
                b.batch_number,
                b.expiry_date.isoformat(),
                str((b.expiry_date - today).days),
                str(b.quantity),
                f"{money_float(D(b.quantity) * D(b.purchase_price)):.2f}",
            ]
            for b in q.order_by(MedicineBatch.expiry_date.asc()).all()
        ]
        if not can_see_profit(current_user):
            headers = headers[:6]
            rows = [r[:6] for r in rows]
            money_cols, text_cols = [], [2, 3]
    elif report_type == "financial":
        eq = db.query(Expense).options(joinedload(Expense.branch)).filter(Expense.category != "supplier_payment")
        if branch_id:
            eq = eq.filter(Expense.branch_id == branch_id)
        expenses = eq.order_by(Expense.expense_date.desc()).all()
        headers = ["Date", "Branch", "Category", "Description", "Method", "Amount (EGP)"]
        money_cols, text_cols = [5], [0]
        rows = [
            [
                e.expense_date.isoformat(),
                nm(e.branch),
                e.category,
                e.description,
                val(e.payment_method),
                f"{e.amount:.2f}",
            ]
            for e in expenses
        ]
    elif report_type == "purchases":
        q = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.supplier), joinedload(PurchaseOrder.branch))
            .order_by(PurchaseOrder.created_at.desc())
        )
        if branch_id:
            q = q.filter(PurchaseOrder.branch_id == branch_id)
        if date_from or date_to:
            p_start, p_end = date_from or date.min, date_to or date.today()
            if p_start > p_end:
                raise HTTPException(status_code=400, detail="date_from must be before date_to")
            q = q.filter(PurchaseOrder.created_at >= datetime.combine(p_start, datetime.min.time()),
                         PurchaseOrder.created_at < datetime.combine(p_end + timedelta(days=1), datetime.min.time()))
            att_title = f"{p_start.isoformat()} {'إلى' if ar else 'to'} {p_end.isoformat()}"
        headers = ["PO Number", "Order Date", "Supplier", "Branch", "Status", "Total (EGP)", "Paid (EGP)", "Remaining (EGP)"]
        money_cols, text_cols = [5, 6, 7], [0, 1]
        rows = [
            [
                p.po_number,
                p.order_date.isoformat() if p.order_date else "",
                nm(p.supplier),
                nm(p.branch),
                val(p.status),
                f"{p.total_amount:.2f}",
                f"{p.paid_amount:.2f}",
                f"{money_float(D(p.total_amount) - D(p.paid_amount)):.2f}",
            ]
            for p in q.limit(SALES_EXPORT_CAP).all()
        ]
        po_n, po_total, po_paid = q.order_by(None).with_entities(
            func.count(PurchaseOrder.id), func.coalesce(func.sum(PurchaseOrder.total_amount), 0.0), func.coalesce(func.sum(PurchaseOrder.paid_amount), 0.0)).one()
        if po_n:
            rows.append(["TOTAL" if not ar else "الإجمالي", f"{po_n} " + ("أمر" if ar else "orders"), "", "", "",
                         f"{money_float(D(po_total)):.2f}", f"{money_float(D(po_paid)):.2f}", f"{money_float(D(po_total) - D(po_paid)):.2f}"])
            if po_n > SALES_EXPORT_CAP:
                rows.append([f"Showing the latest {SALES_EXPORT_CAP} of {po_n} orders; the total covers all of them" if not ar
                             else f"معروض آخر {SALES_EXPORT_CAP} من {po_n} أمر، والإجمالي يشمل الكل", "", "", "", "", "", "", ""])
    else:
        sups = db.query(Supplier).all()
        headers = ["Supplier", "Contact", "Phone", "Payment Terms", "Balance Due (EGP)"]
        money_cols, text_cols = [4], [2]
        rows = [[nm(s), s.contact_person, s.phone, s.payment_terms, f"{s.balance_due:.2f}"] for s in sups]

    if not rows:
        rows = [[val("No records found")] + [""] * (len(headers) - 1)]

    stamp = clock.now().strftime("%Y-%m-%d %H:%M")
    if ar:
        headers = [_AR_HEADERS.get(h, h) for h in headers]
        title = f"فارما كور: {_AR_TITLES[report_type]}" + (f" {att_title}" if att_title and report_type == "attendance" else "")
        subtitle = f"تاريخ الإصدار: {stamp}"
        if att_title and report_type != "attendance":
            subtitle += f" | الفترة: {att_title}"
    else:
        title = f"PharmaCore Report — {report_type.replace('_', ' ').title()}"
        if att_title and report_type == "attendance":
            title = f"PharmaCore Attendance — {att_title}"
        subtitle = f"Generated on {stamp}"
        if att_title and report_type != "attendance":
            subtitle += f" | Period: {att_title}"

    if fmt == "pdf":
        data = build_pdf_report(title, subtitle, headers, rows, lang=lang)
        return Response(
            content=data,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=pharmacore_{report_type}.pdf"},
        )
    else:
        data = build_excel_report(_AR_TITLES[report_type] if ar else report_type, headers, rows, lang=lang, money_cols=money_cols, text_cols=text_cols)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=pharmacore_{report_type}.xlsx"},
        )


# =========================
# 12. NOTIFICATIONS & ALERTS
# =========================
@router.get("/api/notifications")
def list_notifications(
    unread_only: bool = Query(default=False),
    category: Optional[str] = Query(default=None, pattern="^[a-z_]{1,40}$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scan_if_due(db)
    q = _visible_notifications(db, current_user, branch_id).order_by(Notification.created_at.desc(), Notification.id.desc())
    if unread_only:
        q = q.filter(Notification.is_read == False)
    if category:
        q = q.filter(Notification.category == category)
    return [
        {
            "id": n.id,
            "title_en": n.title_en,
            "title_ar": n.title_ar,
            "message_en": n.message_en,
            "message_ar": n.message_ar,
            "category": n.category,
            "severity": n.severity,
            "is_read": n.is_read,
            "branch_id": n.branch_id,
            "created_at": n.created_at.isoformat(),
        }
        for n in q.limit(120).all()
    ]


@router.get("/api/notifications/preferences")
def get_notification_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return {"muted": get_muted(db, current_user), "categories": list(MUTABLE_CATEGORIES)}


@router.put("/api/notifications/preferences")
def put_notification_preferences(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mute alert types for yourself only. Other users and the alert rules themselves are not affected."""
    muted = payload.get("muted")
    if not isinstance(muted, list) or any(not isinstance(c, str) or c not in MUTABLE_CATEGORIES for c in muted):
        raise HTTPException(status_code=422, detail="muted must be a list of: " + ", ".join(MUTABLE_CATEGORIES))
    return {"muted": set_muted(db, current_user, muted)}


@router.post("/api/notifications/scan")
def scan_notifications_now(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Run the alert rules now (low stock, expiry, overdue payables, shift cash difference)."""
    return {"status": "ok", "created": scan_alerts(db)}


@router.post("/api/notifications/{notif_id}/read")
def mark_notification_read(
    notif_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    n = _visible_notifications(db, current_user).filter(Notification.id == notif_id).first()
    if n:
        n.is_read = True
        db.commit()
    return {"status": "ok"}


@router.post("/api/notifications/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ids = [n.id for n in _visible_notifications(db, current_user).filter(Notification.is_read == False).all()]  # noqa: E712
    if ids:
        db.query(Notification).filter(Notification.id.in_(ids)).update({"is_read": True}, synchronize_session=False)
        db.commit()
    return {"status": "ok"}


# =========================
# 13. MULTI-BRANCH & TRANSFERS
# =========================
_BRANCH_EDITABLE = ("name_en", "name_ar", "code", "address", "phone", "manager_name", "is_active")


def branch_etag(b: Branch) -> str:
    return make_etag(b, _BRANCH_EDITABLE)


@router.get("/api/branches")
def list_branches(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    today = clock.today()
    bq = db.query(Branch)
    if current_user.role != "admin" and current_user.branch_id:
        bq = bq.filter(Branch.id == current_user.branch_id)  # other branches' sales are not shown
    branches = bq.order_by(Branch.is_main.desc(), Branch.id.asc()).all()
    out = []
    for b in branches:
        sales_sum = (
            db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id))
            .filter(Sale.branch_id == b.id, Sale.status == "completed")
            .first()
        )
        stock_units = (
            db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
            .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
            .scalar()
        )
        out.append(
            {
                "id": b.id,
                "name_en": b.name_en,
                "name_ar": b.name_ar,
                "code": b.code,
                "address": b.address,
                "phone": b.phone,
                "manager_name": b.manager_name,
                "is_main": b.is_main,
                "is_active": b.is_active,
                "etag": branch_etag(b),
                "total_sales": money_float(D(sales_sum[0] or 0)),
                "total_transactions": int(sales_sum[1] or 0),
                "active_stock_units": int(stock_units or 0),
            }
        )
    return out


@router.post("/api/branches")
def create_branch(
    payload: BranchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    code = payload.code.strip()
    if db.query(Branch).filter(func.lower(Branch.code) == code.lower()).first():
        raise HTTPException(status_code=400, detail="كود الفرع مستخدم بالفعل.")
    b = Branch(**payload.model_dump())
    db.add(b)
    db.flush()
    log_audit(db, "BRANCH_CREATED", "branch", str(b.id), f"Added branch {b.name_en}", user=current_user)
    db.commit()
    return {"id": b.id, "code": b.code}


@router.get("/api/branches/{branch_id}/overview")
def branch_overview(
    branch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Owner view of one branch: sales today and last 30 days, stock by medicine (lowest first),
    items below minimum, units expiring within 60 days, active staff and who is on now."""
    b = db.query(Branch).filter(Branch.id == branch_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="الفرع غير موجود.")
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    since = today_start - timedelta(days=29)

    def sales(lo):
        r = db.query(func.coalesce(func.sum(Sale.total_amount), 0.0), func.count(Sale.id)).filter(
            Sale.branch_id == b.id, Sale.status == "completed", Sale.created_at >= lo).first()
        return {"total": money_float(D(r[0] or 0)), "invoices": int(r[1] or 0)}

    stock_rows = (
        db.query(Medicine, func.coalesce(func.sum(MedicineBatch.quantity), 0))
        .join(MedicineBatch, MedicineBatch.medicine_id == Medicine.id)
        .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
        .group_by(Medicine.id)
        .all()
    )
    stock_rows = sorted(((m, int(q)) for m, q in stock_rows), key=lambda r: r[1])
    below_min = [r for r in stock_rows if r[1] < (r[0].min_stock or 0)]
    expiring_units = (
        db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
        .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active",
                MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=60))
        .scalar()
    )
    on_now = (
        db.query(WorkSession).options(joinedload(WorkSession.user))
        .filter(WorkSession.branch_id == b.id, WorkSession.status == "open").all()
    )
    return {
        "branch": {"id": b.id, "name_en": b.name_en, "name_ar": b.name_ar, "code": b.code, "is_main": b.is_main, "is_active": b.is_active,
                   "address": b.address, "phone": b.phone, "manager_name": b.manager_name},
        "sales_today": sales(today_start),
        "sales_30d": sales(since),
        "stock": {
            "medicines": len(stock_rows),
            "units": sum(r[1] for r in stock_rows),
            "below_min": len(below_min),
            "expiring_60d_units": int(expiring_units or 0),
            "lowest": [{"medicine_id": m.id, "name_en": m.name_en, "name_ar": m.name_ar, "units": q, "min_stock": m.min_stock or 0}
                       for m, q in (below_min or stock_rows)[:8]],
        },
        "staff": {
            "active": db.query(User).filter(User.branch_id == b.id, User.is_active == True).count(),
            "on_now": [{"user_id": w.user_id, "name_en": w.user.full_name_en, "name_ar": w.user.full_name_ar, "since": w.started_at.isoformat()} for w in on_now if w.user],
        },
    }


@router.patch("/api/branches/{branch_id}")
def update_branch(
    branch_id: int,
    payload: BranchUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
    if_match: Optional[str] = Header(default=None),
):
    # lock the row (PostgreSQL) so the tag check and the write are one step; the process lock covers SQLite
    with WRITE_LOCK:
        return _update_branch_locked(branch_id, payload, db, current_user, if_match)


def _update_branch_locked(branch_id, payload, db, current_user, if_match):
    b = db.query(Branch).filter(Branch.id == branch_id).with_for_update().first()
    if not b:
        raise HTTPException(status_code=404, detail="الفرع غير موجود.")
    if not if_match_ok(if_match, branch_etag(b)):
        raise HTTPException(status_code=412, detail="الفرع اتعدّل من شخص تاني بعد ما فتحته. حدّث الصفحة وجرّب تاني.")
    data = payload.model_dump(exclude_unset=True)
    if data.get("code") is not None:
        data["code"] = data["code"].strip()
        if db.query(Branch).filter(func.lower(Branch.code) == data["code"].lower(), Branch.id != b.id).first():
            raise HTTPException(status_code=400, detail="كود الفرع مستخدم بالفعل.")
    if data.get("is_active") is False and b.is_active:
        if b.is_main:
            raise HTTPException(status_code=400, detail="لا يمكن إيقاف الفرع الرئيسي.")
        if not db.query(Branch).filter(Branch.is_active == True, Branch.id != b.id).count():
            raise HTTPException(status_code=400, detail="لا يمكن إيقاف آخر فرع نشط.")
        staff = db.query(User).filter(User.branch_id == b.id, User.is_active == True).count()
        if staff:
            raise HTTPException(status_code=400, detail=f"لا يمكن إيقاف فرع به {staff} موظف نشط. انقل الموظفين لفرع آخر أولاً.")
        units = (
            db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
            .filter(MedicineBatch.branch_id == b.id, MedicineBatch.status == "active", MedicineBatch.quantity > 0)
            .scalar()
        )
        if units:
            raise HTTPException(status_code=400, detail=f"لا يمكن إيقاف فرع به مخزون ({int(units)} وحدة). حوّل المخزون لفرع آخر أولاً.")
    changed = {k: v for k, v in data.items() if v is not None and getattr(b, k) != v}
    diff = "; ".join(f"{k}: {getattr(b, k)} -> {changed[k]}" for k in sorted(changed))
    for k, v in changed.items():
        setattr(b, k, v)
    if changed:
        log_audit(db, "BRANCH_UPDATED", "branch", str(b.id), f"Updated branch {b.name_en}: {diff}"[:2000], user=current_user,
                  severity="warning" if "is_active" in changed else "info")
    db.commit()
    return {"id": b.id, "code": b.code, "is_active": b.is_active, "changed": sorted(changed), "etag": branch_etag(b)}


@router.get("/api/branches/transfers")
def list_transfers(
    limit: int = Query(default=40, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tq = db.query(StockTransfer).options(
        joinedload(StockTransfer.from_branch),
        joinedload(StockTransfer.to_branch),
        joinedload(StockTransfer.medicine),
        joinedload(StockTransfer.creator),
    )
    if current_user.role != "admin" and current_user.branch_id:
        # staff see only the transfers that touch their own branch
        tq = tq.filter(or_(StockTransfer.from_branch_id == current_user.branch_id, StockTransfer.to_branch_id == current_user.branch_id))
    rows = tq.order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc()).offset(offset).limit(limit).all()
    return [
        {
            "id": t.id,
            "from_branch_id": t.from_branch_id,
            "to_branch_id": t.to_branch_id,
            "transfer_number": t.transfer_number,
            "from_branch_en": t.from_branch.name_en if t.from_branch else "",
            "from_branch_ar": t.from_branch.name_ar if t.from_branch else "",
            "to_branch_en": t.to_branch.name_en if t.to_branch else "",
            "to_branch_ar": t.to_branch.name_ar if t.to_branch else "",
            "medicine_name_en": t.medicine.name_en if t.medicine else "",
            "medicine_name_ar": t.medicine.name_ar if t.medicine else "",
            "batch_number": t.batch_number,
            "quantity": t.quantity,
            "status": t.status,
            "notes": t.notes,
            "created_by": t.creator.full_name_en if t.creator else "",
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]


@router.post("/api/branches/transfers")
def create_stock_transfer(
    payload: StockTransferCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager", "pharmacist"])),
):
    if payload.from_branch_id == payload.to_branch_id:
        raise HTTPException(status_code=400, detail="لازم فرع المصدر يختلف عن فرع الوجهة.")
    for bid in (payload.from_branch_id, payload.to_branch_id):
        br = db.query(Branch).filter(Branch.id == bid).first()
        if not br:
            raise HTTPException(status_code=404, detail="الفرع غير موجود.")
        if not br.is_active:
            raise HTTPException(status_code=400, detail="لا يمكن التحويل من أو إلى فرع موقوف.")
    with WRITE_LOCK:
        try:
            allocs = allocate_fefo_batches(db, payload.medicine_id, payload.from_branch_id, payload.quantity)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        seq_val = next_sequence_number(db, "transfer", start_at=100)
        tr_number = f"TR-{date.today().year}-{seq_val:04d}"

        for batch, take_qty in allocs:
            atomic_deduct_batch(db, batch.id, take_qty)
            dest_batch = (
                db.query(MedicineBatch)
                .filter(
                    MedicineBatch.medicine_id == payload.medicine_id,
                    MedicineBatch.branch_id == payload.to_branch_id,
                    MedicineBatch.batch_number == batch.batch_number,
                )
                .first()
            )
            if dest_batch:
                dest_batch.quantity += take_qty
            else:
                dest_batch = MedicineBatch(
                    medicine_id=payload.medicine_id,
                    branch_id=payload.to_branch_id,
                    supplier_id=batch.supplier_id,
                    batch_number=batch.batch_number,
                    manufacture_date=batch.manufacture_date,
                    expiry_date=batch.expiry_date,
                    quantity=take_qty,
                    initial_quantity=take_qty,
                    purchase_price=batch.purchase_price,
                    selling_price=batch.selling_price,
                    status="active",
                )
                db.add(dest_batch)
                db.flush()

            db.add(
                StockMovement(
                    medicine_id=payload.medicine_id,
                    batch_id=batch.id,
                    branch_id=payload.from_branch_id,
                    movement_type="transfer_out",
                    quantity_change=-take_qty,
                    unit_cost=batch.purchase_price,
                    reason=f"Transfer {tr_number} out",
                    user_id=current_user.id,
                )
            )
            db.add(
                StockMovement(
                    medicine_id=payload.medicine_id,
                    batch_id=dest_batch.id,
                    branch_id=payload.to_branch_id,
                    movement_type="transfer_in",
                    quantity_change=take_qty,
                    unit_cost=batch.purchase_price,
                    reason=f"Transfer {tr_number} in",
                    user_id=current_user.id,
                )
            )

        first_batch = allocs[0][0]
        transfer = StockTransfer(
            transfer_number=tr_number,
            from_branch_id=payload.from_branch_id,
            to_branch_id=payload.to_branch_id,
            medicine_id=payload.medicine_id,
            from_batch_id=first_batch.id,
            batch_number=first_batch.batch_number,
            expiry_date=first_batch.expiry_date,
            quantity=payload.quantity,
            status="completed",
            notes=payload.notes,
            created_by=current_user.id,
        )
        db.add(transfer)
        log_audit(db, "STOCK_TRANSFER", "transfer", tr_number, f"Transferred {payload.quantity} units of med #{payload.medicine_id}", user=current_user)
        db.commit()
        return {"status": "completed", "transfer_number": tr_number}


# =========================
# 14. SECURITY, AUDIT LOGS & BACKUP
# =========================
AUDIT_GROUPS = {
    "sales": ("SALE_",),
    "refunds": ("SALE_REFUNDED", "SALE_RETURN"),
    "shifts": ("SHIFT_",),
    "prices": ("MEDICINE_PRICE",),
    "staff": ("USER_", "PASSWORD_", "LOGIN_"),
    "sessions": ("SESSION_",),
    "cashouts": ("SHIFT_CASH_OUT",),
    "money": ("EXPENSE_", "SUPPLIER_PAYMENT", "SUPPLIER_RETURN", "PO_", "ADVANCE_", "PAYROLL_BONUS"),
    "drivers": ("DRIVER_",),
    "attendance": ("ATTENDANCE_",),
    "denied": ("ACCESS_DENIED",),
}


def _audit_filtered_query(
    db: Session,
    action: Optional[str],
    group: Optional[str],
    username: Optional[str],
    severity: Optional[str],
    q: Optional[str],
    date_from: Optional[date],
    date_to: Optional[date],
    branch_id: Optional[int],
    before_id: Optional[int],
    session_id: Optional[int] = None,
):
    qry = db.query(AuditLog)
    if action:
        qry = qry.filter(AuditLog.action == action)
    if group:
        if group not in AUDIT_GROUPS:
            raise HTTPException(status_code=400, detail="Unknown group")
        qry = qry.filter(or_(*[AuditLog.action.like(p + "%") for p in AUDIT_GROUPS[group]]))
    if username:
        qry = qry.filter(AuditLog.username == username)
    if session_id is not None:
        qry = qry.filter(AuditLog.session_id == session_id)
    if severity:
        qry = qry.filter(AuditLog.severity == severity)
    q = normalize_query(q)
    if q:
        like = f"%{escape_like(q)}%"
        qry = qry.filter((AuditLog.details.ilike(like, escape="\\")) | (AuditLog.entity_id == q))
    if date_from:
        qry = qry.filter(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        qry = qry.filter(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if branch_id:
        qry = qry.outerjoin(User, AuditLog.user_id == User.id).filter(
            or_(AuditLog.branch_id == branch_id, and_(AuditLog.branch_id.is_(None), User.branch_id == branch_id))
        )
    if before_id:
        qry = qry.filter(AuditLog.id < before_id)
    return qry.order_by(AuditLog.id.desc())


@router.get("/api/security/audit-logs")
def list_audit_logs(
    limit: int = Query(default=80, ge=1, le=250),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    before_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    logs = _audit_filtered_query(db, action, group, username, severity, q, date_from, date_to, branch_id, before_id, session_id).limit(limit).all()
    return [
        {
            "id": l.id,
            "username": l.username,
            "session_id": l.session_id,
            "branch_id": l.branch_id,
            "action": l.action,
            "entity_type": l.entity_type,
            "entity_id": l.entity_id,
            "details": l.details,
            "ip_address": l.ip_address,
            "severity": l.severity,
            "created_at": l.created_at.isoformat(),
        }
        for l in logs
    ]


@router.get("/api/security/audit-logs/export")
def export_audit_logs(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    limit: int = Query(default=5000, ge=1, le=20000),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
    _guard: None = Depends(export_guard_dependency)):
    """Download the audit trail (same filters as the viewer) as CSV or Excel. Admin only."""
    logs = _audit_filtered_query(db, action, group, username, severity, q, date_from, date_to, branch_id, None, session_id).limit(limit).all()
    # Reading the audit trail in bulk is itself worth a trace (who, which format, how many rows).
    log_audit(db, "AUDIT_LOG_EXPORTED", "system", "", f"{current_user.username} exported the audit log as {fmt}: {len(logs)} rows", user=current_user, request=request)
    db.commit()
    ar = lang == "ar"
    sev_labels = {"info": "معلومة", "warning": "تحذير", "critical": "حرج"}
    headers = (
        ["التاريخ", "المستخدم", "الإجراء", "النوع", "العنصر", "الخطورة", "التفاصيل", "IP", "الجلسة", "الفرع"]
        if ar
        else ["Date", "User", "Action", "Entity Type", "Entity ID", "Severity", "Details", "IP", "Session", "Branch"]
    )
    rows = [
        [
            l.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            l.username,
            l.action,
            l.entity_type,
            l.entity_id,
            (sev_labels.get(l.severity, l.severity) if ar else l.severity),
            l.details,
            l.ip_address,
            l.session_id if l.session_id is not None else "",
            l.branch_id if l.branch_id is not None else "",
        ]
        for l in logs
    ]
    if not rows:
        rows = [["لا توجد سجلات" if ar else "No records found"] + [""] * (len(headers) - 1)]
    if fmt == "xlsx":
        data = build_excel_report("سجل التدقيق" if ar else "audit_log", headers, rows, lang=lang, text_cols=[0, 1, 2, 3, 4, 7])
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=pharmacore_audit_log.xlsx"},
        )
    lines = [",".join('"' + str(sanitize_csv_cell(h)).replace('"', '""') + '"' for h in headers)]
    for r in rows:
        lines.append(",".join('"' + str(sanitize_csv_cell(c)).replace('"', '""') + '"' for c in r))
    data = ("\ufeff" + "\n".join(lines)).encode("utf-8")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=pharmacore_audit_log.csv"},
    )


@router.get("/api/security/backups")
def list_backups(current_user: User = Depends(require_roles(["admin"]))):
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "created_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
        }
        for f in list_backup_files()
    ]


@router.post("/api/security/backup")
def create_backup(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    with WRITE_LOCK:
        try:
            dest = create_backup_file()
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="SQLite database file not found.")
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        detail = f"Created consistent backup {dest.name}"
        if dest.name.endswith(".enc"):
            detail += " (encrypted at rest)"
        log_audit(db, "DATABASE_BACKUP", "system", dest.name, detail, user=current_user)
        db.commit()
        return {"filename": dest.name, "size_kb": round(dest.stat().st_size / 1024, 1)}


@router.get("/api/security/backup/download/{filename}")
def download_backup(
    filename: str,
    current_user: User = Depends(require_roles(["admin"])),
):
    safe_name = Path(filename).name
    target = BACKUP_DIR / safe_name
    if not target.exists() or backup_kind(safe_name) is None:
        raise HTTPException(status_code=404, detail="Backup file not found.")
    try:
        real, is_temp = materialize_backup(target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        content = real.read_bytes()
    finally:
        if is_temp:
            real.unlink()
    download_name = safe_name[:-4] if safe_name.endswith(".enc") else safe_name
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={download_name}"},
    )


class RestoreConfirm(BaseModel):
    """Restoring replaces the whole database, so the client must send the exact filename back."""
    confirm: str = ""


@router.post("/api/security/restore/{filename}/dry-run")
def restore_dry_run(
    filename: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Inspect a snapshot the way a restore would, without touching the live database."""
    safe_name = Path(filename).name
    source = BACKUP_DIR / safe_name
    if not source.exists() or backup_kind(safe_name) is None:
        raise HTTPException(status_code=404, detail="Backup file not found.")
    try:
        report = inspect_backup(source)
    except ValueError as exc:
        log_audit(db, "BACKUP_DRY_RUN_FAILED", "system", safe_name, str(exc), user=current_user, severity="warning")
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc))
    log_audit(db, "BACKUP_DRY_RUN", "system", safe_name,
              f"{current_user.username} verified {safe_name}: {len(report['tables'])} tables, {report['counts'].get('users', 0)} users",
              user=current_user)
    db.commit()
    return {"filename": safe_name, **report}


@router.post("/api/security/restore/{filename}")
def restore_backup(
    filename: str,
    payload: Optional[RestoreConfirm] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    safe_name = Path(filename).name
    if not payload or payload.confirm != safe_name:
        raise HTTPException(
            status_code=409,
            detail=f"confirmation_required: restoring replaces the whole database. Send {{\"confirm\": \"{safe_name}\"}} to proceed.",
        )
    source = BACKUP_DIR / safe_name
    kind = backup_kind(safe_name)
    if not source.exists() or kind is None:
        raise HTTPException(status_code=404, detail="Backup file not found.")

    # Deep-check the file before overwriting the live database (header, integrity, core tables)
    try:
        inspect_backup(source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    live_path = live_sqlite_path()
    plain_source, is_temp = materialize_backup(source)  # already validated above, cannot raise
    try:
        if kind == DUMP_SUFFIX:
            safety_path = _restore_postgres(db, plain_source, live_path)
        else:
            safety_path = _restore_sqlite(db, plain_source, live_path)
    finally:
        if is_temp:
            try:
                plain_source.unlink()
            except OSError:
                pass
    _record_restore(safe_name, safety_path, current_user)
    return {
        "status": "restored",
        "filename": safe_name,
        "safety_backup": safety_path.name,
    }


def _safety_stamp() -> str:
    return clock.now().strftime("%Y%m%d_%H%M%S_%f")


def _restore_postgres(db: Session, plain_source: Path, live_path) -> Path:
    """Replace a PostgreSQL database from a dump; returns the encrypted pre-restore safety copy."""
    if live_path is not None:
        raise HTTPException(status_code=400, detail="This is a PostgreSQL backup; the server is running on SQLite.")
    if not pg_tools_available():
        raise HTTPException(status_code=400, detail="pg_restore is not installed on this server.")
    with WRITE_LOCK:
        safety_path = BACKUP_DIR / f"pre_restore_safety_{_safety_stamp()}{DUMP_SUFFIX}"
        db.close()
        engine.dispose()
        try:
            pg_dump_to(safety_path)
            safety_path = encrypt_backup(safety_path)
            pg_restore_from(plain_source)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
    return safety_path


def _restore_sqlite(db: Session, plain_source: Path, live_path) -> Path:
    """Replace the SQLite file from a snapshot; returns the pre-restore safety copy."""
    if live_path is None:
        raise HTTPException(status_code=400, detail="This is a SQLite backup; the server is running on PostgreSQL.")
    with WRITE_LOCK:
        safety_path = BACKUP_DIR / f"pre_restore_safety_{_safety_stamp()}.db"
        if live_path.exists():
            consistent_backup(live_path, safety_path)
            safety_path = encrypt_backup(safety_path)
        db.close()
        engine.dispose()
        # Use SQLite online backup API to restore cleanly and remove stale WAL/SHM sidecars
        for sidecar in (Path(f"{live_path}-wal"), Path(f"{live_path}-shm")):
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass
        consistent_backup(plain_source, live_path)
    return safety_path


def _record_restore(safe_name: str, safety_path: Path, current_user: User) -> None:
    """End every earlier session and write the audit entry into the restored database."""
    fresh = SessionLocal()
    try:
        # Tokens signed before the restore may point at accounts the backup changed or removed.
        # Bumping every token_version ends all earlier sessions (the owner signs in again).
        ended = "all earlier sessions ended"
        try:
            fresh.execute(User.__table__.update().values(token_version=User.__table__.c.token_version + 1))
        except Exception:
            fresh.rollback()  # a very old backup without the column: its tokens cannot match anyway
            ended = "sessions could not be ended automatically (old backup schema)"
        log_audit(
            fresh,
            "DATABASE_RESTORED",
            "system",
            safe_name,
            f"{current_user.username} restored backup {safe_name}; previous database kept as {safety_path.name}; {ended}",
            username=current_user.username,
            severity="critical",
        )
        fresh.commit()
    finally:
        fresh.close()


# =========================
# 15. SETTINGS
# =========================
@router.get("/api/settings")
def get_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows if not r.key.startswith("alert_mute_user_")}


@router.put("/api/settings")
def update_settings(
    payload: SettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    clean, errors = validate_settings(payload.settings)
    if errors:
        detail = "; ".join(f"{k}: {msg}" for k, msg in errors.items())
        raise HTTPException(status_code=422, detail=f"Invalid settings. {detail}")
    old = {r.key: r.value for r in db.query(SystemSetting).filter(SystemSetting.key.in_(list(clean.keys()))).all()}
    for k, v in clean.items():
        row = db.query(SystemSetting).filter(SystemSetting.key == k).first()
        if row:
            row.value = v
        else:
            db.add(SystemSetting(key=k, value=v))
    log_audit(db, "SETTINGS_UPDATED", "settings", details=audit_summary(old, clean)[:480], user=current_user)
    db.commit()
    return {"status": "updated"}


@router.get("/api/security/role-matrix")
def role_matrix(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Read-only matrix of every role's pages and capabilities (drives the Settings view). Admin only."""
    settings = get_settings_dict(db)
    return {
        "pages": ALL_PAGES,
        "capabilities": list(CAPABILITIES),
        "roles": {role: permissions_for(role, settings) for role in ROLES},
    }
