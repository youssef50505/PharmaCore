"""Read-only data-integrity scan for owner-side data. It only counts and lists ids: it never changes a row.

Each check returns the ids of rows that look wrong. `severity` is "error" for data that is certainly inconsistent
(orphans, impossible times, installments that do not add up) and "warning" for data that may be legitimate
but deserves a look (an open shift left for more than a day, a user on a deactivated branch)."""
from datetime import date, timedelta

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session

from app.models import (
    AdvanceInstallment,
    AuditLog,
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
    Sale,
    SaleItem,
    StockMovement,
    SalaryHistory,
    Shift,
    ShiftMember,
    Supplier,
    User,
    WorkSession,
)
from app.core import clock
from app.modules.finance import ledger
from app.shared.services import D, inventory_cost_on_hand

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


SALE_EPS = 0.02  # money columns are rounded to 2 places; a rounding step may differ by one cent per line


def _sales_money(db: Session):
    """(total does not equal subtotal - discount + tax, subtotal does not equal the sum of its lines). Read-only."""
    bad_total = []
    for sid, sub, disc, tax, total in db.query(Sale.id, Sale.subtotal, Sale.discount_amount, Sale.tax_amount, Sale.total_amount).all():
        if abs(float(total or 0) - (float(sub or 0) - float(disc or 0) + float(tax or 0))) > SALE_EPS:
            bad_total.append(sid)
    lines = (db.query(SaleItem.sale_id.label("sid"), func.sum(SaleItem.line_total).label("s"), func.count(SaleItem.id).label("n"))
             .group_by(SaleItem.sale_id).subquery())
    bad_lines = []
    for sid, sub, line_sum, n in db.query(Sale.id, Sale.subtotal, lines.c.s, lines.c.n).join(lines, lines.c.sid == Sale.id).all():
        if abs(float(sub or 0) - float(line_sum or 0)) > SALE_EPS + 0.01 * int(n or 0):
            bad_lines.append(sid)
    return sorted(bad_total), sorted(bad_lines)


def _sales_stock(db: Session):
    """(sales whose lines and sale stock movements disagree per batch, sales with lines but no sale movement at all).
    Returns (RETURN movements) are a different reference type and never count here."""
    sold = {}
    items_seen = set()
    moved = {}
    moved_sales = set()
    stamp = {}
    # the ledger counts tablets, so a line sold by the box is converted with what one box meant when it was posted
    for sid, bid, qty, upb in (db.query(StockMovement.reference_id, StockMovement.batch_id, func.sum(StockMovement.quantity_change),
                                        func.max(StockMovement.units_per_box))
                               .filter(StockMovement.reference_type == "SALE", StockMovement.movement_type == "sale",
                                       StockMovement.reference_id.isnot(None)).group_by(StockMovement.reference_id, StockMovement.batch_id).all()):
        moved_sales.add(sid)
        if bid is not None:
            moved[(sid, bid)] = -int(qty or 0)
            stamp[(sid, bid)] = max(1, int(upb or 1))
    for sid, bid, unit, qty, tps in (db.query(SaleItem.sale_id, SaleItem.batch_id, SaleItem.unit, SaleItem.quantity, Medicine.tablets_per_strip)
                                     .outerjoin(Medicine, Medicine.id == SaleItem.medicine_id).all()):
        items_seen.add(sid)
        if bid is not None:
            size = {"tablet": 1, "strip": max(1, tps or 1)}.get(unit or "box", stamp.get((sid, bid), 1))
            sold[(sid, bid)] = sold.get((sid, bid), 0) + int(qty or 0) * size
    mismatch = sorted({k[0] for k in set(sold) | set(moved) if k[0] in moved_sales and k[0] in items_seen and sold.get(k, 0) != moved.get(k, 0)})
    return mismatch, sorted(items_seen - moved_sales)


def _inventory_on_the_books(db: Session):
    """What account 1200 says the stock is worth: the opening balance plus every purchase in, minus every cost of
    goods sold, return and write-off out. Read through the same journal the balance sheet reads."""
    opening = ledger.current_opening(db)
    start = opening["as_of"] if opening else date(2000, 1, 1)
    trial = ledger.trial_balance(ledger.journal(db, start, clock.today()))
    for row in trial["accounts"]:
        if row["code"] == ledger.INVENTORY_ACCOUNT:
            return D(str(row["balance"]))
    return D("0")


def _inventory_against_stock(db: Session) -> tuple[list[int], str, str]:
    """Account 1200 against the cost of the batches still on the shelves.

    This is the check that was missing when the shop's opening stock never reached the books: every other check
    compared invoices to invoices and balances to balances, so nothing noticed 1200 drifting to minus ten thousand
    while the shelves held a hundred and thirty-eight thousand of stock. A negative inventory account is not a
    rounding difference - it is stock the books never bought."""
    books, shelves = _inventory_on_the_books(db), inventory_cost_on_hand(db)
    gap = books - shelves
    if not gap:
        return [], "", ""
    return (
        [int(ledger.INVENTORY_ACCOUNT)],
        f"Inventory on the books (1200) is {books:.2f} EGP, the batches on the shelves cost {shelves:.2f} "
        f"(difference {gap:.2f})",
        f"المخزون في الدفاتر (1200) {books:.2f} جنيه، والدفعات اللي على الرفوف تكلفتها {shelves:.2f} "
        f"(الفرق {gap:.2f})",
    )


def _customer_balance_gaps(db: Session) -> tuple[list[int], list[int]]:
    """Customers whose stored debt the recorded movements do not explain, split by whether a hand edit accounts for it.

    A balance with no movement behind it is money the pharmacy cannot show anyone an invoice for: a debt that lost its
    documents (a purged branch, #1449) or one cleared by hand from the customer screen (#1484). The second is a
    legitimate act the owner performed and the audit log already records, so it is a warning; anything else is an
    error, because nothing on file says why the card says what it says.

    Returns (unexplained_ids, hand_edited_ids)."""
    from app.modules.customers.account_service import _movements
    from app.shared.services import D

    edited = {r[0] for r in db.query(AuditLog.entity_id)
              .filter(AuditLog.action == "CUSTOMER_UPDATED", AuditLog.details.like("%Debt balance changed by hand%"))
              .limit(20000).all()}
    # A hand edit can take a balance to zero, and zero is exactly the dangerous end: the card says nothing is owed and
    # the books still carry the receivable. So the customers to look at are those with a balance AND those the audit log
    # says were edited by hand, not only the first set.
    with_balance = {r[0] for r in db.query(Customer.id).filter(Customer.debt_balance != 0).limit(5000).all()}
    candidates = sorted(with_balance | {int(e) for e in edited if str(e).isdigit()})[:5000]
    unexplained, hand_edited = [], []
    for cid in candidates:
        c = db.get(Customer, cid)
        if c is None:
            continue
        explained = sum((m[6] - m[7] for m in _movements(db, cid)), D(0))
        gap = D(c.debt_balance) - explained
        if abs(gap) < D("0.01"):
            continue
        (hand_edited if str(cid) in edited else unexplained).append(cid)
    return unexplained, hand_edited


def run_checks(db: Session) -> list[dict]:
    day_ago = clock.now() - timedelta(days=1)
    three_days = clock.now() - timedelta(days=3)
    bad_sum, bad_count, no_sched = _advance_sums(db)
    unexplained_balances, hand_edited_balances = _customer_balance_gaps(db)
    sale_bad_total, sale_bad_lines = _sales_money(db)
    sale_stock_bad, sale_no_movement = _sales_stock(db)
    inventory_bad, inventory_label_en, inventory_label_ar = _inventory_against_stock(db)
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
        ("sales_total_mismatch", "error", "Sales whose total is not subtotal minus discount plus tax", "فواتير إجماليها مش بيساوي المجموع ناقص الخصم زائد الضريبة", sale_bad_total),
        ("sales_lines_dont_add_up", "error", "Sales whose subtotal is not the sum of their lines", "فواتير مجموعها مش بيساوي مجموع بنودها", sale_bad_lines),
        ("sales_stock_mismatch", "error", "Sales whose lines and stock movements disagree", "فواتير بنودها مش مطابقة لحركة المخزون", sale_stock_bad),
        ("sales_without_stock_movement", "warning", "Sales with lines but no stock movement (stock may not have been deducted)", "فواتير ليها بنود من غير حركة مخزون (ممكن المخزون ما اتخصمش)", sale_no_movement),
        ("customers_balance_unexplained", "error", "Customer balances no movement explains", "أرصدة عملاء مش مشروحة بأي حركة", unexplained_balances),
        ("customers_balance_hand_edited", "warning", "Customer balances a hand edit changed (the audit log records it)", "أرصدة عملاء اتغيرت باليد (مسجلة في سجل التدقيق)", hand_edited_balances),
        ("customers_negative_debt", "error", "Customers with a negative debt balance", "عملاء رصيد مديونيتهم بالسالب", _ids(db, Customer.id, Customer.debt_balance < 0)),
        ("inventory_ledger_vs_stock", "error",
         inventory_label_en or "Inventory on the books matches the batches on the shelves",
         inventory_label_ar or "المخزون في الدفاتر مطابق لتكلفة الدفعات على الرفوف",
         inventory_bad),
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
