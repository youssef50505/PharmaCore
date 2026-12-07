"""The individual integrity checks: orphan rows, advance sums, settled-but-still-due accounts, two open shifts, open shifts with no register, sales money and sales stock, customer balance gaps, and the inventory account against the shelves."""

from datetime import date, timedelta

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session

from app.core import clock
from app.modules.finance import ledger
from app.shared.services import D, inventory_cost_on_hand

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
