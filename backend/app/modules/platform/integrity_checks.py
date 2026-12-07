"""The individual integrity checks: orphan rows, advance sums, settled-but-still-due accounts, two open shifts, open shifts with no register, sales money and sales stock, and customer balance gaps."""

from datetime import timedelta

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
    """(total does not equal subtotal - discounts + tax, subtotal does not equal the sum of its lines). Read-only."""
    # a line's own discount is taken off its `line_total` but not off the sale's subtotal, which is the gross: add it
    # back to compare the subtotal with its lines, and take it off the total on top of the invoice discount (#2088)
    lines = (db.query(SaleItem.sale_id.label("sid"),
                      func.sum(SaleItem.line_total + func.coalesce(SaleItem.discount_amount, 0)).label("s"),
                      func.sum(func.coalesce(SaleItem.discount_amount, 0)).label("d"),
                      func.count(SaleItem.id).label("n"))
             .group_by(SaleItem.sale_id).subquery())
    bad_total = []
    for sid, sub, disc, line_disc, tax, total in (
        db.query(Sale.id, Sale.subtotal, Sale.discount_amount, lines.c.d, Sale.tax_amount, Sale.total_amount)
        .outerjoin(lines, lines.c.sid == Sale.id).all()
    ):
        if abs(float(total or 0) - (float(sub or 0) - float(disc or 0) - float(line_disc or 0) + float(tax or 0))) > SALE_EPS:
            bad_total.append(sid)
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
