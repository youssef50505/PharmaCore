"""Read-only data-integrity scan for owner-side data. It only counts and lists ids: it never changes a row.

Each check returns the ids of rows that look wrong. `severity` is "error" for data that is certainly inconsistent
(orphans, impossible times, installments that do not add up) and "warning" for data that may be legitimate
but deserves a look (an open shift left for more than a day, a user on a deactivated branch)."""
from datetime import timedelta

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session

from app.models import (
    AdvanceInstallment,
    Attendance,
    Branch,
    CashOutRequest,
    Customer,
    EmployeeAdvance,
    Expense,
    Leave,
    MedicineBatch,
    Medicine,
    PayrollBonus,
    SalaryHistory,
    Shift,
    ShiftMember,
    Supplier,
    User,
    WorkSession,
)
from app.core import clock

SAMPLE = 10
EPS = 0.01


def _ids(db: Session, col, *conds) -> list[int]:
    return [r[0] for r in db.query(col).filter(*conds).order_by(col).limit(5000).all()]


def _orphan(db, model, fk_col, parent_model):
    return _ids(db, model.id, fk_col.isnot(None), ~exists().where(parent_model.id == fk_col))


def _advance_sums(db: Session):
    sums = dict(db.query(AdvanceInstallment.advance_id, func.coalesce(func.sum(AdvanceInstallment.amount), 0.0)).group_by(AdvanceInstallment.advance_id).all())
    counts = dict(db.query(AdvanceInstallment.advance_id, func.count(AdvanceInstallment.id)).group_by(AdvanceInstallment.advance_id).all())
    bad_sum, bad_count, no_sched = [], [], []
    for a in db.query(EmployeeAdvance).filter(EmployeeAdvance.status != "cancelled").all():
        if a.id not in counts:
            no_sched.append(a.id)
            continue
        if abs(float(sums.get(a.id, 0)) - float(a.amount)) > EPS:
            bad_sum.append(a.id)
        if counts[a.id] != a.installments:
            bad_count.append(a.id)
    return sorted(bad_sum), sorted(bad_count), sorted(no_sched)


def _settled_with_due(db: Session) -> list[int]:
    return _ids(db, EmployeeAdvance.id, EmployeeAdvance.status == "settled",
                exists().where(and_(AdvanceInstallment.advance_id == EmployeeAdvance.id, AdvanceInstallment.status == "due")))


def _two_open_shifts(db: Session) -> list[int]:
    """One drawer can only have one open shift. A branch may run several drawers at once, so the branch is not the unit."""
    rows = (db.query(Shift.register_id).filter(Shift.status == "open", Shift.register_id.isnot(None))
            .group_by(Shift.register_id).having(func.count(Shift.id) > 1).all())
    return sorted(r[0] for r in rows)


def _open_shifts_without_register(db: Session) -> list[int]:
    return _ids(db, Shift.id, Shift.status == "open", Shift.register_id.is_(None))


def run_checks(db: Session) -> list[dict]:
    day_ago = clock.now() - timedelta(days=1)
    three_days = clock.now() - timedelta(days=3)
    bad_sum, bad_count, no_sched = _advance_sums(db)
    checks = [
        # key, severity, English, Arabic, ids
        ("users_inactive_branch", "warning", "Active staff on a deactivated branch", "موظفون نشطون على فرع موقوف",
         _ids(db, User.id, User.is_active == True, User.branch_id.isnot(None), exists().where(and_(Branch.id == User.branch_id, Branch.is_active == False)))),  # noqa: E712
        ("users_missing_branch", "error", "Staff pointing at a branch that does not exist", "موظفون على فرع غير موجود", _orphan(db, User, User.branch_id, Branch)),
        ("users_negative_salary", "error", "Negative salary", "مرتب بالسالب", _ids(db, User.id, User.salary < 0)),
        ("salary_history_orphan", "error", "Salary history of a missing employee", "سجل مرتب لموظف غير موجود", _orphan(db, SalaryHistory, SalaryHistory.user_id, User)),
        ("shifts_closed_before_open", "error", "Shifts closed before they opened", "شفتات اتقفلت قبل ما تفتح",
         _ids(db, Shift.id, Shift.closed_at.isnot(None), Shift.closed_at < Shift.opened_at)),
        ("shifts_closed_without_time", "error", "Closed shifts with no closing time", "شفتات مقفولة من غير وقت قفل",
         _ids(db, Shift.id, Shift.status == "closed", Shift.closed_at.is_(None))),
        ("shifts_open_with_close_time", "error", "Open shifts that have a closing time", "شفتات مفتوحة ليها وقت قفل",
         _ids(db, Shift.id, Shift.status == "open", Shift.closed_at.isnot(None))),
        ("shifts_in_future", "error", "Shifts that opened in the future", "شفتات بدأت في المستقبل", _ids(db, Shift.id, Shift.opened_at > clock.now() + timedelta(hours=1))),
        ("shifts_open_over_a_day", "warning", "Shifts open for more than 24 hours", "شفتات مفتوحة من أكتر من 24 ساعة", _ids(db, Shift.id, Shift.status == "open", Shift.opened_at < day_ago)),
        ("registers_with_two_open_shifts", "error", "Drawers with two open shifts at once", "درج فيه شفتين مفتوحين", _two_open_shifts(db)),
        ("open_shifts_without_register", "warning", "Open shifts not tied to a cash drawer", "شفتات مفتوحة مش مربوطة بدرج", _open_shifts_without_register(db)),
        ("shifts_negative_cash", "error", "Shifts with negative opening or counted cash", "شفتات بنقدية بالسالب",
         _ids(db, Shift.id, or_(Shift.opening_cash < 0, Shift.counted_cash < 0))),
        ("shift_members_orphan", "error", "Shift members of a missing shift or employee", "أعضاء شفت لشفت أو موظف غير موجود",
         sorted(set(_orphan(db, ShiftMember, ShiftMember.shift_id, Shift)) | set(_orphan(db, ShiftMember, ShiftMember.user_id, User)))),
        ("cash_out_requests_orphan", "error", "Cash-out requests of a missing shift", "طلبات مصروف درج لشفت غير موجود", _orphan(db, CashOutRequest, CashOutRequest.shift_id, Shift)),
        ("advances_installments_dont_add_up", "error", "Advances whose installments do not add up to the amount", "سلف أقساطها مش بتساوي المبلغ", bad_sum),
        ("advances_wrong_installment_count", "error", "Advances with a different installment count than recorded", "سلف عدد أقساطها مختلف عن المسجل", bad_count),
        ("advances_without_schedule", "error", "Advances with no installments", "سلف من غير أقساط", no_sched),
        ("advances_negative_amount", "error", "Advances with zero or negative amount", "سلف بمبلغ صفر أو بالسالب", _ids(db, EmployeeAdvance.id, EmployeeAdvance.amount <= 0)),
        ("advances_orphan", "error", "Advances of a missing employee", "سلف لموظف غير موجود", _orphan(db, EmployeeAdvance, EmployeeAdvance.user_id, User)),
        ("installments_orphan", "error", "Installments of a missing advance", "أقساط لسلفة غير موجودة", _orphan(db, AdvanceInstallment, AdvanceInstallment.advance_id, EmployeeAdvance)),
        ("advances_settled_with_due_installments", "error", "Settled advances that still have due installments", "سلف مسددة وفيها أقساط مستحقة", _settled_with_due(db)),
        ("expenses_bad_amount", "error", "Expenses with zero or negative amount", "مصروفات بمبلغ صفر أو بالسالب", _ids(db, Expense.id, Expense.amount <= 0)),
        ("expenses_orphan", "error", "Expenses on a missing branch", "مصروفات على فرع غير موجود", _orphan(db, Expense, Expense.branch_id, Branch)),
        ("payroll_bonus_orphan", "error", "Bonuses of a missing employee", "مكافآت لموظف غير موجود", _orphan(db, PayrollBonus, PayrollBonus.user_id, User)),
        ("payroll_bonus_negative", "error", "Negative bonuses", "مكافآت بالسالب", _ids(db, PayrollBonus.id, PayrollBonus.amount < 0)),
        ("leaves_end_before_start", "error", "Leaves that end before they start", "إجازات بتنتهي قبل ما تبدأ", _ids(db, Leave.id, Leave.date_to < Leave.date_from)),
        ("leaves_orphan", "error", "Leaves of a missing employee or branch", "إجازات لموظف أو فرع غير موجود",
         sorted(set(_orphan(db, Leave, Leave.user_id, User)) | set(_orphan(db, Leave, Leave.branch_id, Branch)))),
        ("attendance_out_before_in", "error", "Attendance with check-out before check-in", "حضور بانصراف قبل الحضور",
         _ids(db, Attendance.id, Attendance.check_in.isnot(None), Attendance.check_out.isnot(None), Attendance.check_out < Attendance.check_in)),
        ("attendance_orphan", "error", "Attendance of a missing employee", "حضور لموظف غير موجود", _orphan(db, Attendance, Attendance.user_id, User)),
        ("sessions_end_before_start", "error", "Work sessions that ended before they started", "جلسات انتهت قبل ما تبدأ",
         _ids(db, WorkSession.id, WorkSession.ended_at.isnot(None), WorkSession.ended_at < WorkSession.started_at)),
        ("sessions_open_over_3_days", "warning", "Work sessions open for more than 3 days", "جلسات مفتوحة من أكتر من 3 أيام",
         _ids(db, WorkSession.id, WorkSession.status == "open", WorkSession.started_at < three_days)),
        ("batches_negative_stock", "error", "Stock batches with negative quantity", "دفعات مخزون بكمية بالسالب", _ids(db, MedicineBatch.id, or_(MedicineBatch.quantity < 0, MedicineBatch.loose_units < 0))),
        ("batches_orphan", "error", "Stock batches of a missing medicine or branch", "دفعات لدواء أو فرع غير موجود",
         sorted(set(_orphan(db, MedicineBatch, MedicineBatch.medicine_id, Medicine)) | set(_orphan(db, MedicineBatch, MedicineBatch.branch_id, Branch)))),
        ("customers_negative_debt", "error", "Customers with a negative debt balance", "عملاء رصيد مديونيتهم بالسالب", _ids(db, Customer.id, Customer.debt_balance < 0)),
        ("suppliers_negative_balance", "warning", "Suppliers with a negative balance due (overpaid)", "موردين رصيدهم بالسالب (مدفوع زيادة)", _ids(db, Supplier.id, Supplier.balance_due < 0)),
    ]
    return [{"key": k, "severity": sev, "label_en": en, "label_ar": ar, "count": len(ids), "sample_ids": ids[:SAMPLE]} for k, sev, en, ar, ids in checks]


def build_report(db: Session) -> dict:
    results = run_checks(db)
    problems = [r for r in results if r["count"]]
    return {
        "checked_at": clock.now().isoformat(timespec="seconds"),
        "read_only": True,
        "checks_run": len(results),
        "checks_with_findings": len(problems),
        "errors": sum(r["count"] for r in problems if r["severity"] == "error"),
        "warnings": sum(r["count"] for r in problems if r["severity"] == "warning"),
        "ok": not any(r["severity"] == "error" for r in problems),
        "results": results,
    }
