"""Cash-out requests and drawer payments during an open shift (limits, owner approval, voiding)."""
from typing import Optional

from sqlalchemy.orm import Session

from decimal import Decimal
from app.core import clock
from app.core.attribution import current_session_id
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import (
    is_owner,
    can_manage_drawer,
    can_see_expected_cash,
)
from app.core.security import log_audit
from app.modules.finance import ledger as finance_ledger
from app.core.i18n import PURCHASE_NEEDS_RECEIPT
from app.models import (
    CashOutRequest, Expense, Shift, User,
)
from app.shared.dedupe import pg_serialize, window_start
from app.shared.services import D, money_float, money_round
from app.modules.pos.shift_read_model import (
    CASH_OUT_CATEGORIES, cash_outs, cash_out_threshold,
    cash_out_requests_out, drawer_condition, shift_figures,
)
from app.modules.pos.shift_lifecycle import user_holds_drawer
from app.modules.pos.schemas import CashOutDecision, CashOutReject, ShiftCashOut

def load_cash_out_request(db: Session, request_id: int) -> CashOutRequest:
    req = db.query(CashOutRequest).filter(CashOutRequest.id == request_id).with_for_update().first()
    if not req:
        raise ApiError(404, "cash_out_request_not_found", "Request not found.")
    return req


def shift_cash_out(db: Session, current_user: User, shift_id: int, payload: ShiftCashOut):
    """Record money paid out of the drawer. It lowers the expected cash, so the closing count does not show a shortage."""
    if not can_manage_drawer(current_user):
        raise ApiError(403, "drawer_forbidden", "You are not allowed to record drawer payments.")
    if payload.category in finance_ledger.PURCHASE_CATEGORIES:
        raise ApiError(400, "purchase_needs_receipt", PURCHASE_NEEDS_RECEIPT)
    if payload.category not in CASH_OUT_CATEGORIES:
        raise ApiError(400, "cash_out_category_invalid", "Unknown category.")
    amount = money_round(D(payload.amount))  # what is stored is what is compared with the limit
    if amount < Decimal("0.01"):
        raise ApiError(400, "amount_too_small", "Amount must be at least 0.01.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise ApiError(404, "shift_not_found", "Shift not found.")
        if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise ApiError(403, "shift_wrong_branch", "This shift belongs to another branch.")
        if shift.status != "open":
            raise ApiError(400, "shift_closed", "This shift is already closed.")
        # Cash leaving the drawer is closing it seen from the other side: the same test `close_shift` uses, so the
        # person the count would be refused for cannot empty the till first. A handover is the way in.
        if not user_holds_drawer(db, shift, current_user):
            log_audit(db, "SHIFT_CASH_OUT_REFUSED", "shift", str(shift.id),
                      f"{current_user.username} tried to take cash out of a drawer they do not hold.",
                      user=current_user, severity="warning")
            db.commit()
            raise ApiError(403, "shift_not_your_drawer",
                           "Only the opener, a member of this shift, or the owner can take cash out of this drawer.")
        pg_serialize(db, f"cashout:{shift.id}", "shift", shift.id)
        limit = cash_out_threshold(db)
        since = window_start()
        dup_exp = (db.query(Expense)
                   .filter(Expense.branch_id == shift.branch_id, Expense.shift_id == shift.id,
                           Expense.category == payload.category, Expense.description == payload.description.strip(),
                           Expense.amount == money_float(amount), Expense.reference_no == payload.reference_no.strip(),
                           Expense.recorded_by == current_user.id, Expense.payment_method == "cash", Expense.created_at >= since).first())
        if dup_exp:  # double-click or retry on THIS drawer: report the cash-out the first request recorded
            return {"id": dup_exp.id, "amount": dup_exp.amount, "cash_outs": cash_outs(db, shift), "requests": cash_out_requests_out(db, shift, current_user)}
        # The limit counts what already left this drawer (paid or waiting), whoever recorded it, so a big payout
        # cannot be split into small ones and a handover does not reset the drawer's allowance. Voided cash-outs and
        # cancelled or rejected requests no longer count.
        already = Decimal("0")
        # the limit is the owner's approval line for cash leaving the drawer: only the owner is above it. The
        # grantable "see expected cash" capability used to exempt its holder, which meant unlimited drawer cash
        if limit > 0 and not is_owner(current_user):
            already = sum((D(e.amount) for e in db.query(Expense).filter(
                drawer_condition(Expense, shift, shift.opened_at, shift.closed_at or clock.now()),
                Expense.payment_method == "cash",
                Expense.category != "supplier_payment").all()), Decimal("0"))
            already += sum((D(r.amount) for r in db.query(CashOutRequest).filter(
                CashOutRequest.shift_id == shift.id, CashOutRequest.status == "pending").all()), Decimal("0"))
        # The `not is_owner(current_user)` in this condition is load bearing for authorization, not only for the limit:
        # a request exists only for a non-owner, which is what makes `approve_cash_out` safe with a plain `is_owner`
        # check and no "the approver is not the requester" comparison. If the owner ever files a request, or the limit
        # is ever applied to them, the owner can approve their own payout. tests/test_cashout_request_never_owner_1868.py
        # pins it; do not simplify this condition without reading that test.
        if limit > 0 and not is_owner(current_user) and already + amount > limit:
            dup_req = (db.query(CashOutRequest)
                       .filter(CashOutRequest.shift_id == shift.id, CashOutRequest.requested_by == current_user.id, CashOutRequest.status == "pending",
                               CashOutRequest.category == payload.category, CashOutRequest.description == payload.description.strip(),
                               CashOutRequest.amount == money_float(amount), CashOutRequest.reference_no == payload.reference_no.strip(),
                               CashOutRequest.created_at >= since).first())
            if dup_req:
                return {"pending": True, "request_id": dup_req.id, "amount": dup_req.amount, "threshold": money_float(limit),
                        "cash_outs": cash_outs(db, shift), "requests": cash_out_requests_out(db, shift, current_user)}
            req = CashOutRequest(shift_id=shift.id, branch_id=shift.branch_id, category=payload.category,
                                 description=payload.description.strip(), amount=money_float(amount),
                                 reference_no=payload.reference_no.strip(), requested_by=current_user.id,
                                 session_id=current_session_id(), created_at=clock.now())
            db.add(req)
            db.flush()
            log_audit(db, "SHIFT_CASH_OUT_REQUESTED", "cash_out_request", str(req.id),
                      f"Shift {shift.id}: {req.category} {req.amount:.2f} EGP above {limit:.2f}, {req.description}, receipt {req.reference_no or 'none'}. Waiting for the owner.",
                      user=current_user, severity="warning")
            db.commit()
            return {"pending": True, "request_id": req.id, "amount": req.amount, "threshold": money_float(limit),
                    "cash_outs": cash_outs(db, shift), "requests": cash_out_requests_out(db, shift, current_user)}
        exp = Expense(branch_id=shift.branch_id, shift_id=shift.id, category=payload.category,
                      description=payload.description.strip(), amount=money_float(amount), payment_method="cash",
                      reference_no=payload.reference_no.strip(), recorded_by=current_user.id,
                      session_id=current_session_id(), created_at=clock.now())
        db.add(exp)
        db.flush()
        # A drawer can be asked to pay out more cash than it holds (an electricity bill on a quiet morning). The
        # owner may still need it paid, so this never blocks the payment: it names the figure the payout leaves the
        # drawer at, because that is how a shift closes short with nobody able to say why. The figure is the same
        # `shift_figures` the close shows, so the warning and the count cannot disagree.
        warning = None
        before = D(shift_figures(db, shift).get("expected_cash") or 0) + amount  # the drawer before this payout
        if before < amount:
            warning = {"expected_cash": money_float(before), "amount": money_float(amount),
                       "shortfall": money_float(money_round(amount - before)), "blocking": False}
        log_audit(db, "SHIFT_CASH_OUT", "expense", str(exp.id),
                  f"Shift {shift.id}: {exp.category} {exp.amount:.2f} EGP, {exp.description}, receipt {exp.reference_no or 'none'}",
                  user=current_user, severity="warning" if not exp.reference_no else "info")
        if finance_ledger.defaulted_expense_account(exp.category):
            log_audit(db, "EXPENSE_CATEGORY_DEFAULTED", "expense", str(exp.id),
                      f"{exp.category} has no account of its own in the chart, so it is booked to "
                      f"{finance_ledger.DEFAULT_EXPENSE_ACCOUNT} (miscellaneous).",
                      user=current_user, severity="warning")
        db.commit()
    out = {"id": exp.id, "amount": exp.amount}
    if warning:
        out["warning"] = warning
    out["cash_outs"] = cash_outs(db, shift)
    out["requests"] = cash_out_requests_out(db, shift, current_user)
    return out


def shift_cash_out_void(db: Session, current_user: User, shift_id: int, expense_id: int):
    """The person who recorded a drawer payment (or the owner) can cancel it while the shift is still open."""
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        exp = db.query(Expense).filter(Expense.id == expense_id).first()
        if not shift or not exp or exp.branch_id != shift.branch_id:
            raise ApiError(404, "record_not_found", "Record not found.")
        if shift.status != "open":
            raise ApiError(400, "shift_closed", "This shift is already closed.")
        # the recorder or the owner, not whoever holds the grantable "see expected cash" capability: voiding a
        # payment puts drawer cash back without anyone counting it
        if not is_owner(current_user) and exp.recorded_by != current_user.id:
            raise ApiError(403, "cash_out_cancel_forbidden", "Only the person who recorded it or the owner can cancel it.")
        if not is_owner(current_user) and db.query(CashOutRequest.id).filter(CashOutRequest.expense_id == exp.id).first():
            # the owner approved this payout: the person who asked for it cannot undo the owner's decision
            raise ApiError(403, "cash_out_cancel_forbidden", "The owner approved this payment. Only the owner can cancel it.")
        if exp.category == "supplier_payment" or exp.payment_method != "cash" or exp.created_at < shift.opened_at:
            raise ApiError(400, "cash_out_not_in_shift", "This record does not belong to the open shift.")
        if exp.shift_id is not None and exp.shift_id != shift.id:
            raise ApiError(400, "cash_out_not_in_shift", "This record belongs to another drawer.")
        log_audit(db, "SHIFT_CASH_OUT_VOIDED", "expense", str(exp.id), f"Shift {shift.id}: {exp.description} {exp.amount:.2f} EGP",
                  user=current_user, severity="warning")
        # an approved request must not keep pointing at a payment that no longer exists
        db.query(CashOutRequest).filter(CashOutRequest.expense_id == exp.id).update({"expense_id": None})
        db.delete(exp)
        db.commit()
    return {"ok": True}


def list_cash_out_requests(db: Session, current_user: User, shift_id: int):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise ApiError(404, "shift_not_found", "Shift not found.")
    if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
        raise ApiError(403, "shift_wrong_branch", "This shift belongs to another branch.")
    return cash_out_requests_out(db, shift, current_user)


def approve_cash_out(db: Session, current_user: User, request_id: int, payload: Optional[CashOutDecision]):
    # the owner, not the grantable "see expected cash" capability: this decides money leaving the drawer
    if not is_owner(current_user):
        raise ApiError(403, "cash_out_decide_forbidden", "Only the owner approves drawer payments.")
    with WRITE_LOCK:
        req = load_cash_out_request(db, request_id)
        if req.status != "pending":
            raise ApiError(400, "cash_out_request_decided", "This request was already decided.")
        shift = db.query(Shift).filter(Shift.id == req.shift_id).with_for_update().first()
        if not shift or shift.status != "open":
            raise ApiError(400, "shift_closed", "The shift is closed, the request can not be approved.")
        exp = Expense(branch_id=req.branch_id, shift_id=req.shift_id, category=req.category, description=req.description,
                      amount=req.amount, payment_method="cash", reference_no=req.reference_no or "",
                      recorded_by=req.requested_by, session_id=req.session_id, created_at=clock.now())
        db.add(exp)
        db.flush()
        req.status, req.decided_by, req.decided_at, req.expense_id = "approved", current_user.id, clock.now(), exp.id
        req.decision_note = (payload.note if payload else "").strip()
        log_audit(db, "SHIFT_CASH_OUT_APPROVED", "cash_out_request", str(req.id),
                  f"Shift {shift.id}: owner approved {req.amount:.2f} EGP ({req.description}), expense {exp.id}.", user=current_user)
        if finance_ledger.defaulted_expense_account(exp.category):
            log_audit(db, "EXPENSE_CATEGORY_DEFAULTED", "expense", str(exp.id),
                      f"{exp.category} has no account of its own in the chart, so it is booked to "
                      f"{finance_ledger.DEFAULT_EXPENSE_ACCOUNT} (miscellaneous).",
                      user=current_user, severity="warning")
        db.commit()
    return {"id": req.id, "status": req.status, "expense_id": exp.id, "cash_outs": cash_outs(db, shift), "requests": cash_out_requests_out(db, shift, current_user)}


def reject_cash_out(db: Session, current_user: User, request_id: int, payload: CashOutReject):
    if not is_owner(current_user):
        raise ApiError(403, "cash_out_decide_forbidden", "Only the owner decides on drawer payments.")
    with WRITE_LOCK:
        req = load_cash_out_request(db, request_id)
        if req.status != "pending":
            raise ApiError(400, "cash_out_request_decided", "This request was already decided.")
        req.status, req.decided_by, req.decided_at, req.decision_note = "rejected", current_user.id, clock.now(), payload.note.strip()
        log_audit(db, "SHIFT_CASH_OUT_REJECTED", "cash_out_request", str(req.id),
                  f"Owner rejected {req.amount:.2f} EGP ({req.description}): {req.decision_note}", user=current_user, severity="warning")
        db.commit()
    shift = db.query(Shift).filter(Shift.id == req.shift_id).first()
    return {"id": req.id, "status": req.status, "requests": cash_out_requests_out(db, shift, current_user)}


def cancel_cash_out_request(db: Session, current_user: User, request_id: int):
    with WRITE_LOCK:
        req = load_cash_out_request(db, request_id)
        if req.requested_by != current_user.id and not is_owner(current_user):
            raise ApiError(403, "cash_out_cancel_forbidden", "Only the person who asked or the owner can cancel it.")
        if req.status != "pending":
            raise ApiError(400, "cash_out_request_decided", "This request was already decided.")
        req.status, req.decided_by, req.decided_at = "cancelled", current_user.id, clock.now()
        log_audit(db, "SHIFT_CASH_OUT_REQUEST_CANCELLED", "cash_out_request", str(req.id),
                  f"{req.amount:.2f} EGP ({req.description}) request cancelled.", user=current_user)
        db.commit()
    return {"ok": True}
