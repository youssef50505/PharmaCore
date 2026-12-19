"""A customer's credit account: collecting debt payments and the statement of every movement on it."""
from datetime import date, datetime, time
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from decimal import Decimal
from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError, clean_idempotency_key
from app.core.permissions import has_role, is_owner
from app.core.security import in_own_branch, log_audit
from app.models import (AuditLog, Branch, Customer, CustomerPayment, CustomerPaymentAllocation, CustomerWriteOff,
                        Expense, PartyOpeningBalance, Sale, SaleReturn, Shift, User)
from app.modules.pos.shift_lifecycle import open_shift_for
from app.modules.pos.shift_read_model import credit_debt_part
from app.shared.document_identity import CUSTOMER_STATEMENT, paper_identity
from app.shared.services import D, build_pdf_report, get_settings_dict, money_float, money_for_column, money_round, seller_block
from app.shared.print_format import document_date, document_money

_CHUNK = 500
PAYMENT_METHODS = ("cash", "card", "instapay", "wallet")


def _require_staff(user: User) -> None:
    if not has_role(user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "role_forbidden", "Your role cannot work with customer accounts.")


def _customer(db: Session, customer_id: int) -> Customer:
    c = db.get(Customer, customer_id)
    if not c:
        raise ApiError(404, "customer_not_found", "Customer not found.")
    return c


def payment_out(p: CustomerPayment) -> dict:
    return {"id": p.id, "customer_id": p.customer_id, "branch_id": p.branch_id, "amount": money_float(D(p.amount)), "method": p.method,
            "note": p.note or "", "created_at": p.created_at.isoformat() if p.created_at else None}


def _customer_rows(db: Session, customer_id: int) -> dict:
    """Every row the statement reads, loaded once and shared by the movement replay and the per-invoice replay.

    Six queries, whatever the customer's size. The statement opens on every visit to the card, and before this the
    per-invoice replay ran one statement per chunk of invoice ids, so a customer with 1100 invoices cost 23 statements
    against 15 for a customer with three (#2042). The returns and the allocations are joined through `sales` instead
    of being asked for with an `IN (...)` list of every invoice id, so there is no chunk to loop over.
    """
    opening = db.query(PartyOpeningBalance).filter_by(kind="customer", party_id=customer_id).first()
    sales = db.query(Sale).filter(Sale.customer_id == customer_id).order_by(Sale.id).all()
    # An outer join, because a return that came back without an invoice names its customer directly and has no
    # sale to join through (#1711). They belong in the same list: the movement replay needs them and the per-invoice
    # replay skips them by their null sale_id, so this stays one query.
    returns = (db.query(SaleReturn).outerjoin(Sale, Sale.id == SaleReturn.sale_id)
               .filter(or_(Sale.customer_id == customer_id, SaleReturn.customer_id == customer_id))
               .order_by(SaleReturn.id).all())
    allocations = (db.query(CustomerPaymentAllocation).join(Sale, Sale.id == CustomerPaymentAllocation.sale_id)
                   .filter(Sale.customer_id == customer_id).all())
    payments = (db.query(CustomerPayment).filter(CustomerPayment.customer_id == customer_id)
                .order_by(CustomerPayment.id).all())
    write_offs = (db.query(CustomerWriteOff).filter(CustomerWriteOff.customer_id == customer_id)
                  .order_by(CustomerWriteOff.id).all())
    refund_audit: dict = {}
    refunded_ids = [str(s.id) for s in sales if s.status == "refunded"]
    if refunded_ids:
        # only the refunded sales, never every sale: this is the one list that stays small
        for a in db.query(AuditLog).filter(AuditLog.action == "SALE_REFUNDED",
                                           AuditLog.entity_id.in_(refunded_ids)).all():
            refund_audit[a.entity_id] = a.created_at
    return {"opening": opening, "sales": sales, "returns": returns, "allocations": allocations,
            "payments": payments, "write_offs": write_offs, "refund_audit": refund_audit}


def _open_invoices(db: Session, customer_id: int, rows: Optional[dict] = None) -> list:
    """The customer's unpaid invoices, oldest first, each with what is still open on it (#2006).

    Replayed from the same rows the statement replays and in the same order, so a payment is applied to the invoices
    the customer reads on their statement - one rule, one place. A return takes its debt part off its own invoice; a
    payment that already carries allocations takes its rows off those invoices; a payment or write-off recorded before
    allocations existed (and a write-off, which names no invoice) comes off the oldest open invoice first, which is
    what the statement's running balance has always shown.

    `rows` is `_customer_rows(...)` when the caller already loaded it: the statement does, so the whole page costs one
    load rather than one per replay (#2042).
    """
    rows = rows if rows is not None else _customer_rows(db, customer_id)
    sales = [s for s in rows["sales"] if s.payment_method == "credit"]
    if not sales:
        return []
    open_by_sale = {}
    for s in sales:
        unpaid = max(Decimal("0"), D(s.total_amount) - D(s.amount_paid))
        if unpaid > 0:
            open_by_sale[s.id] = unpaid
    if not open_by_sale:
        return []
    ids = set(open_by_sale)
    for r in rows["returns"]:
        if r.sale_id in ids:
            part = D(r.debt_part) if r.debt_part is not None else Decimal("0")
            open_by_sale[r.sale_id] = max(Decimal("0"), open_by_sale[r.sale_id] - part)
    allocated_payment_ids = set()
    for a in rows["allocations"]:
        if a.sale_id in ids:
            allocated_payment_ids.add(a.payment_id)
            open_by_sale[a.sale_id] = max(Decimal("0"), open_by_sale[a.sale_id] - D(a.amount))
    ordered = [(s, open_by_sale[s.id]) for s in sales if open_by_sale.get(s.id, Decimal("0")) > 0]
    unnamed = sum((D(p.amount) for p in rows["payments"] if p.id not in allocated_payment_ids), Decimal("0"))
    unnamed += sum((D(w.amount) for w in rows["write_offs"]), Decimal("0"))
    out = []
    for s, remaining in ordered:
        if unnamed >= remaining:
            unnamed -= remaining
            continue
        out.append((s, remaining - unnamed))
        unnamed = Decimal("0")
    return out


_BUCKET_KEYS = ("current", "1-30", "31-60", "61-90", "90+")


def _age_bucket(days: int) -> str:
    """The receivable bucket for an invoice `days` old. Same edges as the supplier side in purchases_service, which
    buckets by due date because a supplier carries payment terms; a customer has none, so the age of the invoice is
    what the owner chases."""
    if days <= 0:
        return "current"
    if days <= 30:
        return "1-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


def _open_invoice_rows(db: Session, c: Customer, today: date, rows: Optional[dict] = None):
    """(rows, buckets) for one customer, built from `_open_invoices` - one replay, three readers.

    `paid` is what the invoice no longer asks for, less the part a return took off it: total - returned - open. It is
    arithmetic, not a stored column, because the stored `amount_paid` never followed a cross-invoice allocation.
    """
    loaded = rows if rows is not None else _customer_rows(db, c.id)
    invoices = _open_invoices(db, c.id, loaded)
    # the returns that took debt off each invoice, from the same load the replay used: no second query per chunk
    ids = {sale.id for sale, _ in invoices}
    returned_by_sale: dict = {}
    for r in loaded["returns"]:
        if r.sale_id in ids:
            part = D(r.debt_part) if r.debt_part is not None else Decimal("0")
            returned_by_sale[r.sale_id] = returned_by_sale.get(r.sale_id, Decimal("0")) + part
    rows, buckets = [], {k: Decimal("0") for k in _BUCKET_KEYS}
    for sale, open_amount in invoices:
        returned = returned_by_sale.get(sale.id, Decimal("0"))
        total = D(sale.total_amount)
        days = (today - sale.created_at.date()).days if sale.created_at else 0
        buckets[_age_bucket(days)] += open_amount
        rows.append({"sale_id": sale.id, "invoice_number": sale.invoice_number,
                     "date": sale.created_at.date().isoformat() if sale.created_at else None,
                     "total": money_float(total), "returned": money_float(returned),
                     "paid": money_float(total - returned - open_amount),
                     "open": money_float(open_amount), "days_overdue": max(0, days)})
    return rows, buckets


def open_invoices(db: Session, customer_id: int, user: User) -> dict:
    """What is still open on each of the customer's invoices, and how late it is (#1723).

    Before this the only per-invoice number anywhere was `total - amount_paid`, which ignores the returns and the
    allocations that came off the same invoice: the owner could see a debt of 550.00 and no way to say which invoice
    it belonged to. `_open_invoices` is the same replay a payment is applied from, so this is the figure the money
    actually follows - not a second opinion.
    """
    _require_staff(user)
    c = _customer(db, customer_id)
    rows, buckets = _open_invoice_rows(db, c, clock.today())
    return {"customer": {"id": c.id, "name_en": c.name_en, "name_ar": c.name_ar or "", "phone": c.phone},
            "invoices": rows,
            "total_open": money_float(sum((D(r["open"]) for r in rows), Decimal("0"))),
            "aging": {k: money_float(v) for k, v in buckets.items()}}


def customer_aging(db: Session, user: User) -> dict:
    """Receivables by age, in the same shape as the supplier payables aging (#2082).

    Same buckets, same summary keys: `customers`, `total_outstanding`. The supplier side buckets by due date; a customer
    carries no payment terms, so the bucket is the age of the invoice.

    A customer who owes but has no open invoice rows stays on the report: their balance came from a per-party opening or a
    manual edit, it is inside account 1100, and dropping the row left the receivables report short by exactly those
    customers while the total still looked authoritative. Their debt sits in the current bucket, because an undated
    balance is not overdue.

    `debt_balance` is the stored figure and `net_balance` is the derived position beside it, as `balance_due` and
    `net_balance` sit together on a supplier.
    """
    _require_staff(user)
    today = clock.today()
    out = []
    for c in db.query(Customer).all():
        debt = D(c.debt_balance)
        if debt == Decimal("0"):
            continue
        rows, buckets = _open_invoice_rows(db, c, today)
        open_total = sum((D(r["open"]) for r in rows), Decimal("0"))
        overdue = sum((D(r["open"]) for r in rows if r["days_overdue"] > 0), Decimal("0"))
        dates = [r["date"] for r in rows if r["date"]]
        unexplained = debt - open_total
        if unexplained:
            buckets["current"] = buckets.get("current", Decimal("0")) + unexplained
        out.append({"customer_id": c.id, "name_en": c.name_en, "name_ar": c.name_ar or "",
                    "debt_balance": money_float(debt),
                    "net_balance": money_float(debt),
                    "open_total": money_float(open_total),
                    "buckets": {k: money_float(v) for k, v in buckets.items()},
                    "overdue_total": money_float(overdue),
                    "max_days_overdue": max([r["days_overdue"] for r in rows] or [0]),
                    "oldest_invoice": min(dates) if dates else None})
    out.sort(key=lambda e: e["open_total"], reverse=True)
    return {"customers": out,
            "total_outstanding": money_float(sum((D(e["net_balance"]) for e in out), Decimal("0")))}


def record_payment(db: Session, customer_id: int, payload, user: User, idem_key: Optional[str] = None) -> dict:
    """The customer pays part or all of their debt. Cash goes into the drawer, so a cash payment needs an open shift."""
    _require_staff(user)
    if payload.method not in PAYMENT_METHODS:
        raise ApiError(400, "payment_method_invalid", "Payment method must be cash, card, instapay or wallet.")
    if not in_own_branch(user, payload.branch_id):
        raise ApiError(403, "branch_forbidden", "The user may only take payments in their own branch.")
    if money_round(D(payload.amount)) <= 0:
        raise ApiError(400, "payment_amount_invalid", "Payment amount must be at least 0.01.")
    if not db.get(Branch, payload.branch_id):
        raise ApiError(404, "branch_not_found", "Branch not found.")
    # Header first, then the legacy body field, like sales/returns/delivery: the key has to land on the payment row
    # itself so the unique index still stops a replay after the middleware's 24h row expires (#2382).
    key = clean_idempotency_key(idem_key, payload.idempotency_key)
    with WRITE_LOCK:
        if key:
            prior = db.query(CustomerPayment).filter(CustomerPayment.idempotency_key == key).first()
            if prior:
                if prior.customer_id != customer_id or money_round(D(prior.amount)) != money_round(D(payload.amount)):
                    # 422 like the Idempotency-Key middleware and the sales/returns/delivery endpoints: one code, one status
                    raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for a different payment.")
                now = db.get(Customer, customer_id)
                return {**payment_out(prior), "debt_balance": money_float(D(now.debt_balance)),
                        "loyalty_points_earned": int(money_round(D(prior.amount)) // Decimal("20")),
                        "loyalty_points": int(now.loyalty_points or 0)}
        # lock order is shift first, then the customer - the same order sales, returns, refunds and
        # remittances take them. Taking the customer row first here while a return on that customer holds
        # the shift row and waits on the customer deadlocks both requests on PostgreSQL.
        if not db.query(Customer.id).filter(Customer.id == customer_id).first():
            raise ApiError(404, "customer_not_found", "Customer not found.")
        drawer = None
        if payload.method == "cash":
            try:
                # cash goes into a drawer; the row lock serializes against shift close, like a sale
                drawer = open_shift_for(db, payload.branch_id, user, lock=True)
            except ApiError as exc:
                # the drawer lookup's own refusal names a sale, which is not what the cashier is doing here, and it
                # is English only on an Arabic screen (#1779)
                if exc.code == "shift_required":
                    raise ApiError(409, "shift_required",
                                   "الكاش بيتحط في الدرج. افتح وردية على درجك قبل ما تسجل دفعة كاش من العميل. "
                                   "(Cash goes into the drawer: open a shift on your drawer before taking a cash "
                                   "payment from the customer.)")
                raise
        else:
            # card and wallet money never touches the drawer; tag the shift only when the branch has exactly one open
            open_rows = db.query(Shift).filter(Shift.branch_id == payload.branch_id, Shift.status == "open").limit(2).all()
            drawer = open_rows[0] if len(open_rows) == 1 else None
        # row lock: with several server processes on PostgreSQL the process-wide lock alone would not stop two payments overdrawing the debt
        # populate_existing: the idempotency probe above may have put a stale copy in the identity map
        c = db.query(Customer).filter(Customer.id == customer_id).with_for_update().populate_existing().first()
        if not c:  # deleted between the existence check and the lock
            raise ApiError(404, "customer_not_found", "Customer not found.")
        amount = money_round(D(payload.amount))
        debt = D(c.debt_balance)
        if amount > debt:
            raise ApiError(400, "payment_exceeds_debt", f"The customer owes {money_float(debt):.2f}; cannot take more.")
        c.debt_balance = money_float(debt - amount)
        # points follow money actually paid: a credit sale earns on the part paid up front, so the payment that
        # settles the rest of the debt earns on what it pays (same 1 point per 20 EGP as a sale)
        points_earned = int(amount // Decimal("20"))
        if points_earned > 0:
            c.loyalty_points = int(c.loyalty_points or 0) + points_earned
        # read the invoices this money settles BEFORE the payment row exists. `_open_invoices` treats a payment with no
        # allocations as unattributed money and takes it off the oldest invoice first, so a payment added first was
        # counted twice - once as unattributed and once by the allocation loop below - and the allocation landed on the
        # newest invoice instead of the oldest (#1723).
        open_before = _open_invoices(db, c.id)
        p = CustomerPayment(customer_id=c.id, branch_id=payload.branch_id, shift_id=drawer.id if drawer else None,
                            user_id=user.id, amount=money_float(amount), method=payload.method,
                            note=payload.note.strip(), idempotency_key=key)
        db.add(p)
        db.flush()
        # which invoices this money settled, oldest first, so the ledger can book each branch its own share (#2006)
        left = amount
        for sale, open_amount in open_before:
            if left <= 0:
                break
            take = min(left, open_amount)
            db.add(CustomerPaymentAllocation(payment_id=p.id, sale_id=sale.id, amount=money_float(take)))
            left -= take
        log_audit(db, "CUSTOMER_DEBT_PAYMENT", "customer", str(c.id),
                  f"{money_float(amount):.2f} EGP by {payload.method}" + (f" (+{points_earned} loyalty points)" if points_earned else ""),
                  user=user)
        db.commit()
        db.refresh(p)
        return {**payment_out(p), "debt_balance": money_float(D(c.debt_balance)),
                "loyalty_points_earned": points_earned, "loyalty_points": int(c.loyalty_points or 0)}


def write_off_row(w: CustomerWriteOff) -> dict:
    return {"id": w.id, "customer_id": w.customer_id, "amount": money_float(D(w.amount)), "reason": w.reason or "",
            "written_off_by": w.written_off_by, "created_at": w.created_at.isoformat() if w.created_at else None}


def write_off_debt(db: Session, customer_id: int, payload, user: User) -> dict:
    """The owner gives up on part or all of a customer's debt, with a document behind it (issue #1484).

    Owner only, because it is money the pharmacy decided not to collect. The card, the statement and the ledger all
    move together: `debt_balance` drops, a `CustomerWriteOff` explains why, and the ledger books the loss once
    (Dr bad debt / Cr 1100) instead of leaving 1100 carrying a receivable that will never arrive."""
    if not is_owner(user):
        raise ApiError(403, "write_off_owner_only", "Only the owner can write off a customer's debt.")
    amount = money_round(D(payload.amount))
    if amount <= 0:
        raise ApiError(400, "write_off_amount_invalid", "The amount to write off must be at least 0.01.")
    reason = (payload.reason or "").strip()
    if len(reason) < 3:
        raise ApiError(400, "write_off_reason_required", "Write a reason for writing the debt off.")
    with WRITE_LOCK:
        c = db.query(Customer).filter(Customer.id == customer_id).with_for_update().populate_existing().first()
        if not c:
            raise ApiError(404, "customer_not_found", "Customer not found.")
        debt = D(c.debt_balance)
        if amount > debt:
            raise ApiError(400, "write_off_exceeds_debt", f"The customer owes {money_float(debt):.2f}; cannot write off more.")
        c.debt_balance = money_float(debt - amount)
        w = CustomerWriteOff(customer_id=c.id, amount=money_for_column(CustomerWriteOff.amount, amount), reason=reason, written_off_by=user.id)
        db.add(w)
        # The same event as an expense row, because the profit and loss reads expenses: one transaction, so the
        # document, the card and the loss cannot part company. The ledger books this category against the receivable
        # (1100) rather than a money account, since nothing was paid and nothing was collected.
        branch_id = user.branch_id or db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
        db.add(Expense(branch_id=branch_id, category="bad_debt",
                       description=f"Customer #{c.id} debt written off: {reason}"[:255],
                       amount=money_for_column(Expense.amount, amount), payment_method="internal",
                       expense_date=clock.today(), recorded_by=user.id))
        db.flush()
        log_audit(db, "CUSTOMER_DEBT_WRITTEN_OFF", "customer", str(c.id),
                  f"{money_float(amount):.2f} EGP written off (balance was {money_float(debt):.2f}): {reason}",
                  user=user, severity="warning")
        db.commit()
        db.refresh(w)
        return {**write_off_row(w), "debt_balance": money_float(D(c.debt_balance))}


def list_write_offs(db: Session, customer_id: int, user: User) -> list:
    _require_staff(user)
    _customer(db, customer_id)
    rows = (db.query(CustomerWriteOff).filter(CustomerWriteOff.customer_id == customer_id)
            .order_by(CustomerWriteOff.id.desc()).limit(200).all())
    return [write_off_row(w) for w in rows]


def list_payments(db: Session, customer_id: int, user: User) -> list:
    _require_staff(user)
    _customer(db, customer_id)
    rows = db.query(CustomerPayment).filter(CustomerPayment.customer_id == customer_id).order_by(CustomerPayment.id.desc()).limit(200).all()
    return [payment_out(p) for p in rows]


def _date(value: Optional[str], field: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(400, "date_invalid", f"{field} must be YYYY-MM-DD.")


_PAYMENT_METHOD_AR = {"cash": "نقدي", "card": "فيزا", "instapay": "إنستاباي", "wallet": "محفظة", "credit": "آجل"}


def _opening_move(rows: dict) -> list:
    """The debt the shop recorded on its first day.

    It is real debt it entered on purpose: the statement shows it as a line, the way the supplier statement shows the
    supplier's opening, instead of leaving it in `unreconciled`."""
    opening = rows["opening"]
    if opening is None or D(opening.amount) <= 0:
        return []
    return [(datetime.combine(opening.as_of, time.min), -1, "opening", "OPENING",
             "Opening balance", "رصيد افتتاحي", D(opening.amount), Decimal("0"))]


def _credit_sale_moves(rows: dict) -> list:
    """Credit sales that left debt, the returns against them, and the refunds that cancelled it."""
    moves = []
    sales = [s for s in rows["sales"] if s.payment_method == "credit"]
    by_id = {s.id: s for s in sales}
    for s in sales:
        unpaid = max(Decimal("0"), D(s.total_amount) - D(s.amount_paid))
        if unpaid > 0:
            moves.append((s.created_at, 0, "sale", s.invoice_number, "Credit sale", "بيع آجل", unpaid, Decimal("0")))
    if not by_id:
        return moves
    returns = [r for r in rows["returns"] if r.sale_id in by_id]
    returned_sale_ids = {r.sale_id for r in returns}
    done: dict = {}
    for r in returns:
        s = by_id[r.sale_id]
        part = D(r.debt_part) if r.debt_part is not None else credit_debt_part(s, D(r.refund_amount), done.get(r.sale_id, Decimal("0")))
        done[r.sale_id] = done.get(r.sale_id, Decimal("0")) + D(r.refund_amount)
        if part > 0:
            moves.append((r.created_at, 1, "return", s.invoice_number, "Return on credit sale", "مرتجع على بيع آجل", Decimal("0"), part))
    refunded = [s for s in sales if s.status == "refunded" and s.id not in returned_sale_ids]
    when = rows["refund_audit"]
    for s in refunded:
        unpaid = D(s.refund_debt_cancelled) if s.refund_debt_cancelled is not None else (
            max(Decimal("0"), D(s.total_amount) - D(s.amount_paid)))
        if unpaid > 0 and str(s.id) in when:
            moves.append((when[str(s.id)], 1, "refund", s.invoice_number, "Refund of credit sale", "رد قيمة بيع آجل", Decimal("0"), unpaid))
    return moves


def _door_collection_moves(rows: dict) -> list:
    """Pay-at-the-door sales the driver collected short, and the returns or refunds that cancelled that debt.

    A driver who collected less than the bill at the door puts the difference on the customer's debt: the statement
    has to show that debit, or the debt it created looks like an unexplained manual edit. A later return/refund
    cancels the still-unpaid part of it (the paid part went back as cash): show that credit too."""
    from app.modules.pos.delivery_service import expected_cash  # local import: pos imports customers' models through sales
    moves = []
    door = [s for s in rows["sales"] if s.cash_at_door]
    door_by_id = {s.id: s for s in door}
    for s in door:
        short = max(Decimal("0"), expected_cash(s) - D(s.delivery_collected or 0))
        if s.delivery_status == "delivered" and short > 0:
            moves.append((s.delivered_at or s.created_at, 0, "delivery_shortfall", s.invoice_number,
                          "Short collection at the door", "تحصيل ناقص عند الباب", short, Decimal("0")))
    if not door_by_id:
        return moves
    door_returns = [r for r in rows["returns"] if r.sale_id in door_by_id and r.debt_part is not None]
    for r in door_returns:
        if D(r.debt_part) > 0:
            moves.append((r.created_at, 1, "return", door_by_id[r.sale_id].invoice_number,
                          "Return cancels door-collection debt", "مرتجع يلغي مديونية التحصيل عند الباب", Decimal("0"), D(r.debt_part)))
    door_returned = {r.sale_id for r in door_returns}
    door_refunded = [s for s in door
                     if s.status == "refunded" and s.id not in door_returned and s.delivery_status == "delivered"]
    when = rows["refund_audit"]
    for s in door_refunded:
        cancelled = D(s.refund_debt_cancelled) if s.refund_debt_cancelled is not None else (
            max(Decimal("0"), expected_cash(s) - D(s.delivery_collected or 0)))
        if cancelled > 0 and str(s.id) in when:
            moves.append((when[str(s.id)], 1, "refund", s.invoice_number,
                          "Refund cancels door-collection debt", "رد قيمة يلغي مديونية التحصيل عند الباب", Decimal("0"), cancelled))
    return moves


def _invoice_less_return_moves(rows: dict) -> list:
    """Returns that came back without an invoice and settled part of the balance (#1711).

    The card drops by that amount and nothing else on the statement explains it, which is the unexplained balance
    #1484 was about. The return document is the explanation: one credit line per return, under its own number.

    Read from the statement's own load (#2042): an invoice-less return sits in `rows["returns"]` beside the
    invoice-linked ones, so replaying it costs no query of its own."""
    return [(r.created_at, 1, "return", f"RET-{r.id:05d}", "Return invoice settles balance",
             "مرتجع بدون فاتورة يسدد المديونية", Decimal("0"), D(r.debt_part))
            for r in rows["returns"]
            if r.sale_id is None and r.debt_part is not None and D(r.debt_part) > 0]


def _write_off_moves(rows: dict) -> list:
    """Debt the owner gave up collecting. A credit, so the statement explains the balance it lowered instead of
    reporting the write-off as an unexplained gap (issue #1484)."""
    return [(w.created_at, 3, "write_off", f"WO-{w.id}", "Debt written off", "ديون معدومة", Decimal("0"), D(w.amount))
            for w in rows["write_offs"]]


def _payment_moves(rows: dict) -> list:
    """What the customer paid against the debt."""
    return [(p.created_at, 2, "payment", f"PAY-{p.id}", f"Payment ({p.method})",
             f"دفعة ({_PAYMENT_METHOD_AR.get(p.method, p.method)})", Decimal("0"), D(p.amount))
            for p in rows["payments"]]


def _movements(db: Session, customer_id: int, rows: Optional[dict] = None) -> list:
    """Every change to the customer's debt, rebuilt from what happened: the first-day opening, credit sales, returns,
    refunds and payments.

    `rows` is `_customer_rows(...)` when the caller already loaded it, so the statement pays for one load instead of
    one per replay (#2042)."""
    rows = rows if rows is not None else _customer_rows(db, customer_id)
    moves = []
    moves += _opening_move(rows)
    moves += _credit_sale_moves(rows)
    moves += _invoice_less_return_moves(rows)
    moves += _door_collection_moves(rows)
    moves += _payment_moves(rows)
    moves += _write_off_moves(rows)
    moves.sort(key=lambda m: (m[0], m[1]))
    return moves


def unexplained_part(db: Session, customer: Customer, moves: Optional[list] = None,
                     purged_refs: frozenset = frozenset()) -> Decimal:
    """The part of the customer's `debt_balance` that the recorded movements do not explain.

    `purged_refs` names documents about to be deleted (their invoice numbers and `PAY-<id>` payment references): the
    movements pointing at them are taken out first, so a caller can ask what the balance would look like after a purge
    without doing it. Returns a Decimal, so a caller comparing to zero is comparing money, not floats."""
    moves = _movements(db, customer.id) if moves is None else moves
    explained = sum((m[6] - m[7] for m in moves), Decimal("0"))
    if purged_refs:
        explained -= sum((m[6] - m[7] for m in moves if m[3] in purged_refs), Decimal("0"))
    return D(customer.debt_balance) - explained


def statement(db: Session, customer_id: int, date_from: Optional[str], date_to: Optional[str], user: User) -> dict:
    """Running-balance statement of a customer's debt. Balances are rebuilt from the movements; `unreconciled` is the part of the
    current debt_balance they do not explain (an owner's manual edit, or debt from before payments were recorded)."""
    _require_staff(user)
    c = _customer(db, customer_id)
    df, dt = _date(date_from, "from"), _date(date_to, "to")
    if df and dt and df > dt:
        raise ApiError(400, "date_range_invalid", "The 'from' date is after the 'to' date.")
    lo = datetime.combine(df, time.min) if df else None
    hi = datetime.combine(dt, time.max) if dt else None
    balance, opening, lines = Decimal("0"), Decimal("0"), []
    loaded = _customer_rows(db, customer_id)  # one load, shared by the movement replay and the per-invoice one
    moves = _movements(db, customer_id, loaded)  # built once: the reconciliation below reuses it
    for when, _o, kind, ref, desc, desc_ar, debit, credit in moves:
        if hi and when > hi:
            continue
        balance += debit - credit
        if lo and when < lo:
            opening = balance
            continue
        lines.append({"date": when.isoformat(), "type": kind, "reference": ref, "description": desc, "description_ar": desc_ar,
                      "debit": money_float(debit), "credit": money_float(credit), "balance": money_float(balance)})
    # the running balance above is the replay the customer reads; this is the per-invoice answer to "which invoice
    # is still open", from the same rows a payment is applied from
    open_rows, open_buckets = _open_invoice_rows(db, c, clock.today(), loaded)
    return {"customer": {"id": c.id, "name_en": c.name_en, "name_ar": c.name_ar or "", "phone": c.phone},
            "from": df.isoformat() if df else None, "to": dt.isoformat() if dt else None,
            "opening_balance": money_float(opening), "lines": lines,
            "closing_balance": money_float(balance), "current_debt_balance": money_float(D(c.debt_balance)),
            "unreconciled": money_float(unexplained_part(db, c, moves)),
            "open_invoices": open_rows,
            "aging": {k: money_float(v) for k, v in open_buckets.items()}}


_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_STATEMENT_LABELS = {
    "ar": {"title": "كشف حساب عميل", "headers": ["التاريخ", "البيان", "مدين", "دائن", "الرصيد"],
           "opening": "رصيد سابق", "closing": "الرصيد المستحق", "customer": "العميل", "phone": "تليفون",
           "unreconciled": "جزء من المديونية مش مشروح بحركة مسجلة",
           "gap": "فرق عن الحركات المسجلة", "gap_after": "حركات بعد نهاية الفترة أو غير مشروحة"},
    "en": {"title": "Customer statement", "headers": ["Date", "Description", "Debit", "Credit", "Balance"],
           "opening": "Opening balance", "closing": "Balance due", "customer": "Customer", "phone": "Phone",
           "unreconciled": "part of the debt no recorded movement explains",
           "gap": "difference not explained by the listed movements", "gap_after": "movements after the period, or unexplained"},
}


def _st_money(value, lang: str) -> str:
    """Money as the customer reads it - the one printed-money shape every document now shares."""
    return document_money(value, lang)


def _st_date(iso: str, lang: str) -> str:
    """A statement date: ٠١/١٢/٢٠٢٦ for a person, 2026-12-01 for a machine. Latin inside a hyphenated date breaks
    around neighbouring Arabic text in the PDF builder, so the Arabic form is day/month/year."""
    return document_date(iso, lang)


def statement_document_rows(data: dict, lang: str = "ar") -> list:
    """The printed statement's table, shared by the PDF and its tests.

    The closing row is the customer's actual current debt balance - the number the pharmacist collects - never
    the balance of recorded movements: a customer who owes 180 must not be handed a paper saying 0.00. When the
    listed movements do not reach that figure, a bridge row says so and carries the difference, so the column
    still adds up to the closing row and the reader can see why it is not the sum of the movements."""
    lab = _STATEMENT_LABELS.get(lang, _STATEMENT_LABELS["ar"])
    zero = _st_money(0, lang)
    rows = [["", lab["opening"], zero, zero, _st_money(data.get("opening_balance", 0), lang)]]
    running = D(data.get("opening_balance") or 0)
    for line in data.get("lines", []):
        desc = line.get("description_ar") if lang == "ar" else line.get("description")
        desc = desc or line.get("description") or ""
        # An Arabic document does not carry an English token where a reference goes: an opening line has no document
        # number, so it is named in the reader's language rather than left as "OPENING".
        ref = line.get("reference") or ""
        if lang == "ar" and ref == "OPENING":
            ref = "افتتاحي"
        if ref and ref not in desc:
            desc = f"{desc} {ref}".strip()
        running += D(line.get("debit") or 0) - D(line.get("credit") or 0)
        rows.append([
            _st_date(line.get("date", ""), lang),
            desc,
            _st_money(line.get("debit", 0), lang),
            _st_money(line.get("credit", 0), lang),
            _st_money(line.get("balance", 0), lang),
        ])
    owed = D(data.get("current_debt_balance") or 0)
    gap = owed - running
    if gap:
        label = lab["gap_after"] if (data.get("from") or data.get("to")) else lab["gap"]
        rows.append([
            "", label,
            _st_money(gap if gap > 0 else 0, lang),
            _st_money(-gap if gap < 0 else 0, lang),
            _st_money(owed, lang),
        ])
    rows.append(["", lab["closing"], "", "", _st_money(owed, lang)])
    return rows


def statement_document_subtitle(data: dict, lang: str = "ar") -> str:
    lab = _STATEMENT_LABELS.get(lang, _STATEMENT_LABELS["ar"])
    c = data.get("customer") or {}
    name = (c.get("name_ar") or c.get("name_en") or "") if lang == "ar" else (c.get("name_en") or c.get("name_ar") or "")
    parts = [f"{lab['customer']}: {name}"]
    if c.get("phone"):
        parts.append(f"{lab['phone']}: {c['phone']}")
    if data.get("from") or data.get("to"):
        parts.append(f"{_st_date(data.get('from') or '', lang)} - {_st_date(data.get('to') or '', lang)}")
    unexplained = D(data.get("unreconciled") or 0)
    if unexplained:
        # the screen discloses the part of the debt no movement explains; the paper must say it too, or the
        # customer's own arithmetic will not match the closing row
        parts.append(f"{lab['unreconciled']}: {_st_money(unexplained, lang)}")
    return " · ".join(parts)


def statement_pdf(db: Session, customer_id: int, date_from: Optional[str], date_to: Optional[str], lang: str, user: User):
    """The statement as the pharmacist hands it to the customer: same numbers as the screen, Arabic by default."""
    data = statement(db, customer_id, date_from, date_to, user)
    lang = "en" if str(lang).lower().startswith("en") else "ar"
    lab = _STATEMENT_LABELS[lang]
    # The customer holding this paper has to be able to tell which registered shop issued it (#2594). A statement is
    # a view of a balance, not a document issued once, so there is no frozen row to read and none is invented: the
    # seller block is the settings as of the print date, and the paper says so on its own line.
    settings = get_settings_dict(db)
    paper_settings, identity_note = paper_identity(db, CUSTOMER_STATEMENT, 0, settings, None, lang)
    return build_pdf_report(lab["title"], statement_document_subtitle(data, lang), lab["headers"],
                            statement_document_rows(data, lang), lang=lang,
                            extra=seller_block(paper_settings, identity_note, lang))
