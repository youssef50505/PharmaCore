"""Shifts and the cash drawer.

Expected cash = opening cash + cash sales made during the shift - cash refunds paid during the shift
                - cash expenses - cash supplier payments recorded during the shift.
Only the owner sees the expected amount before closing. Shift manager and pharmacist count the drawer blind
and the owner sees the difference afterwards. Any role that works a shift can close it (the owner can deny individuals).
"""
from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.core.attribution import current_session_id
from app.core.database import WRITE_LOCK, get_db
from app.shared.dedupe import pg_serialize, window_start
from app.models import (
    AuditLog,
    Branch,
    CashOutRequest,
    Expense,
    Sale,
    SaleReturn,
    Shift,
    ShiftCorrection,
    ShiftHandover,
    ShiftMember,
    SupplierPayment,
    SystemSetting,
    User,
    WorkSession,
)
from app.core.permissions import (
    can_close_shift,
    can_manage_drawer,
    can_see_expected_cash,
    can_see_shift_figures,
)
from app.schemas import ShiftClose, ShiftHandoverIn, ShiftOpen, ShiftReopen
from app.core.security import get_current_user, log_audit
from app.modules.auth.sessions import close_session, shared_mode_on
from app.shared.services import D, money_float, money_round
from app.core import clock

router = APIRouter()

CASH_OUT_CATEGORIES = {"utilities", "maintenance", "other", "rent", "marketing", "supplies", "transport"}
CORRECTION_TYPES = {"cash_adjustment", "drawer_short", "drawer_over", "other"}
DEFAULT_CASH_OUT_THRESHOLD = "200"


class ShiftCashOut(BaseModel):
    """Money taken out of the drawer during the shift (e.g. an electricity bill)."""
    category: str = "utilities"
    description: str = Field(min_length=3, max_length=255)
    amount: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    reference_no: str = Field(default="", max_length=80)


class ShiftCorrectionIn(BaseModel):
    """An owner's administrative correction on a closed shift: a signed cash amount and a written reason."""
    correction_type: str = "cash_adjustment"
    adjustment_amount: float = Field(ge=-1_000_000, le=1_000_000, allow_inf_nan=False)
    reason: str = Field(min_length=3, max_length=255)


def _branch_for(user: User, branch_id: Optional[int], db: Session) -> int:
    bid = branch_id or user.branch_id
    if user.role != "admin" and user.branch_id:
        bid = user.branch_id
    if not bid:
        main = db.query(Branch).filter(Branch.is_main == True).first() or db.query(Branch).first()
        bid = main.id if main else None
    if not bid or not db.query(Branch.id).filter(Branch.id == bid).first():
        raise HTTPException(status_code=400, detail="Branch not found.")
    return bid


def _handovers(db: Session, shift: Shift) -> list:
    return db.query(ShiftHandover).filter(ShiftHandover.shift_id == shift.id).order_by(ShiftHandover.id).all()


def _segment(db: Session, shift: Shift):
    """The drawer is counted again at every handover, so expected cash restarts from the last counted amount."""
    last = db.query(ShiftHandover).filter(ShiftHandover.shift_id == shift.id).order_by(ShiftHandover.id.desc()).first()
    if last:
        return last.created_at, D(last.counted_cash)
    return shift.opened_at, D(shift.opening_cash)


def _window(shift: Shift, start=None):
    return (start or shift.opened_at), (shift.closed_at or clock.now())


def _figures(db: Session, shift: Shift) -> dict:
    start, opening = _segment(db, shift)
    start, end = _window(shift, start)
    sales = (
        db.query(Sale)
        .filter(Sale.branch_id == shift.branch_id, Sale.created_at >= start, Sale.created_at <= end,
                Sale.status.in_(("completed", "refunded")))
        .all()
    )
    by_method: dict[str, Decimal] = {}
    for s in sales:
        if s.status == "completed":
            by_method[s.payment_method] = by_method.get(s.payment_method, Decimal("0")) + D(s.total_amount)
    cash_sales = sum((D(s.total_amount) for s in sales if s.payment_method == "cash"), Decimal("0"))

    # cash handed back for refunds during this shift (the sale itself may belong to an earlier shift)
    refund_rows = (
        db.query(AuditLog.entity_id)
        .filter(AuditLog.action == "SALE_REFUNDED", AuditLog.created_at >= start, AuditLog.created_at <= end)
        .all()
    )
    refund_ids = [int(r[0]) for r in refund_rows if str(r[0]).isdigit()]
    refunds_cash = Decimal("0")
    if refund_ids:
        refunded = db.query(Sale).filter(Sale.id.in_(refund_ids), Sale.branch_id == shift.branch_id,
                                         Sale.payment_method == "cash").all()
        refunds_cash = sum((D(s.total_amount) for s in refunded), Decimal("0"))

    # returns made in this shift (partial or full): money goes back the way the sale was paid
    returns = db.query(SaleReturn).filter(SaleReturn.branch_id == shift.branch_id,
                                          SaleReturn.created_at >= start, SaleReturn.created_at <= end).all()
    returns_total = sum((D(r.refund_amount) for r in returns), Decimal("0"))
    refunds_cash += sum((D(r.refund_amount) for r in returns if r.refund_method == "cash"), Decimal("0"))
    # the sales total of this shift is net of returns on its own invoices that are still open
    shift_sale_ids = {s.id for s in sales if s.status == "completed"}
    for r in returns:
        if r.sale_id is None or r.sale_id in shift_sale_ids:
            by_method[r.refund_method] = by_method.get(r.refund_method, Decimal("0")) - D(r.refund_amount)

    expenses_cash = sum(
        (D(e.amount) for e in db.query(Expense).filter(
            Expense.branch_id == shift.branch_id, Expense.payment_method == "cash",
            Expense.created_at >= start, Expense.created_at <= end,
            Expense.category != "supplier_payment").all()),
        Decimal("0"),
    )
    supplier_cash = sum(
        (D(p.amount) for p in db.query(SupplierPayment).filter(
            SupplierPayment.payment_method == "cash", SupplierPayment.paid_at >= start,
            SupplierPayment.paid_at <= end,
            # rows written before the branch column existed (NULL) keep counting everywhere until backfilled
            or_(SupplierPayment.branch_id == shift.branch_id, SupplierPayment.branch_id.is_(None))).all()),
        Decimal("0"),
    )
    expected = money_round(opening + cash_sales - refunds_cash - expenses_cash - supplier_cash)
    return {
        "invoices": sum(1 for s in sales if s.status == "completed"),
        "sales_total": money_float(sum(by_method.values(), Decimal("0"))),
        "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(by_method.items())],
        "cash_sales": money_float(cash_sales),
        "cash_refunds": money_float(refunds_cash),
        "returns_total": money_float(returns_total),
        "cash_expenses": money_float(expenses_cash),
        "cash_supplier_payments": money_float(supplier_cash),
        "expected_cash": money_float(expected),
    }


def _by_person(db: Session, shift: Shift) -> list:
    """Owner only: cash in and out of the drawer during the shift, per person, with the sessions they worked under."""
    start, opening = _segment(db, shift)
    start, end = _window(shift, start)
    acc: dict[int, dict] = {}

    def row(uid, sid):
        r = acc.setdefault(uid, {"user_id": uid, "session_ids": set(), "cash_sales": Decimal("0"), "cash_refunds": Decimal("0"),
                                 "cash_expenses": Decimal("0"), "cash_supplier_payments": Decimal("0")})
        if sid:
            r["session_ids"].add(sid)
        return r

    for sl in db.query(Sale).filter(Sale.branch_id == shift.branch_id, Sale.created_at >= start, Sale.created_at <= end,
                                    Sale.payment_method == "cash", Sale.status.in_(("completed", "refunded"))).all():
        row(sl.cashier_id, sl.session_id)["cash_sales"] += D(sl.total_amount)
    for a in db.query(AuditLog).filter(AuditLog.action == "SALE_REFUNDED", AuditLog.created_at >= start, AuditLog.created_at <= end).all():
        if not str(a.entity_id).isdigit() or a.user_id is None:
            continue
        sl = db.query(Sale).filter(Sale.id == int(a.entity_id), Sale.branch_id == shift.branch_id, Sale.payment_method == "cash").first()
        if sl:
            row(a.user_id, a.session_id)["cash_refunds"] += D(sl.total_amount)
    for e in db.query(Expense).filter(Expense.branch_id == shift.branch_id, Expense.payment_method == "cash", Expense.created_at >= start,
                                      Expense.created_at <= end, Expense.category != "supplier_payment").all():
        if e.recorded_by:
            row(e.recorded_by, e.session_id)["cash_expenses"] += D(e.amount)
    for rt in db.query(SaleReturn).filter(SaleReturn.branch_id == shift.branch_id, SaleReturn.refund_method == "cash",
                                          SaleReturn.created_at >= start, SaleReturn.created_at <= end).all():
        row(rt.user_id, None)["cash_refunds"] += D(rt.refund_amount)
    for p in db.query(SupplierPayment).filter(SupplierPayment.payment_method == "cash", SupplierPayment.paid_at >= start,
                                              SupplierPayment.paid_at <= end,
                                              or_(SupplierPayment.branch_id == shift.branch_id, SupplierPayment.branch_id.is_(None))).all():
        if p.paid_by:
            row(p.paid_by, p.session_id)["cash_supplier_payments"] += D(p.amount)
    users = {u.id: u for u in db.query(User).filter(User.id.in_(list(acc))).all()} if acc else {}
    out = []
    for uid, r in sorted(acc.items()):
        net = r["cash_sales"] - r["cash_refunds"] - r["cash_expenses"] - r["cash_supplier_payments"]
        out.append({"user_id": uid, "name": _name(users.get(uid)), "session_ids": sorted(r["session_ids"]),
                    "cash_sales": money_float(r["cash_sales"]), "cash_refunds": money_float(r["cash_refunds"]),
                    "cash_expenses": money_float(r["cash_expenses"]),
                    "cash_supplier_payments": money_float(r["cash_supplier_payments"]), "net": money_float(net)})
    return out


def _name(u: Optional[User]) -> dict:
    return {"en": u.full_name_en if u else "", "ar": u.full_name_ar if u else ""}


def _handover_out(h: ShiftHandover, owner: bool) -> dict:
    d = {"id": h.id, "from": _name(h.from_user), "to": _name(h.to_user),
         "at": h.created_at.isoformat() if h.created_at else None}
    if owner:  # the owner alone sees the numbers; everyone else counted blind
        d.update(counted_cash=h.counted_cash, expected_cash=h.expected_cash, difference=h.difference,
                 reason=h.reason, notes=h.notes)
    return d


def _cash_outs(db: Session, shift: Shift) -> list:
    end = shift.closed_at or clock.now()
    rows = (
        db.query(Expense)
        .filter(Expense.branch_id == shift.branch_id, Expense.payment_method == "cash",
                Expense.created_at >= shift.opened_at, Expense.created_at <= end,
                Expense.category != "supplier_payment")
        .order_by(Expense.id).all()
    )
    return [{"id": e.id, "at": e.created_at.isoformat() if e.created_at else None, "category": e.category,
             "description": e.description, "amount": e.amount, "reference_no": e.reference_no or "",
             "by": _name(e.recorder), "by_id": e.recorded_by} for e in rows]


def _cash_out_threshold(db: Session) -> Decimal:
    row = db.query(SystemSetting).filter(SystemSetting.key == "cash_out_approval_threshold").first()
    try:
        return D(row.value if row and str(row.value).strip() != "" else DEFAULT_CASH_OUT_THRESHOLD)
    except Exception:
        return D(DEFAULT_CASH_OUT_THRESHOLD)


def _requests_out(db: Session, shift: Shift, user: User) -> list:
    """The owner sees every pending request, everybody else only their own."""
    q = db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id, CashOutRequest.status == "pending")
    if not can_see_expected_cash(user):
        q = q.filter(CashOutRequest.requested_by == user.id)
    return [{"id": r.id, "at": r.created_at.isoformat() if r.created_at else None, "category": r.category,
             "description": r.description, "amount": r.amount, "reference_no": r.reference_no or "",
             "by": _name(r.requester), "by_id": r.requested_by, "status": r.status} for r in q.order_by(CashOutRequest.id).all()]


def _all_requests(db: Session, shift: Shift) -> list:
    """Owner print: every cash-out request of the shift with how it ended."""
    rows = db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id).order_by(CashOutRequest.id).all()
    users = {u.id: u for u in db.query(User).filter(User.id.in_([r.decided_by for r in rows if r.decided_by])).all()} if rows else {}
    return [{"id": r.id, "at": r.created_at.isoformat() if r.created_at else None, "category": r.category,
             "description": r.description, "amount": r.amount, "reference_no": r.reference_no or "",
             "by": _name(r.requester), "status": r.status, "decided_by": _name(users.get(r.decided_by)) if r.decided_by else None,
             "decision_note": r.decision_note or ""} for r in rows]


def _slip(db: Session, shift: Shift, fig: dict, closed_by: dict, owner: bool) -> dict:
    slip = {
        "shift_id": shift.id, "branch_name_en": shift.branch.name_en if shift.branch else "", "branch_name_ar": shift.branch.name_ar if shift.branch else "",
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else None,
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None, "opened_by": _name(shift.opener),
        "closed_by": closed_by, "invoices": fig["invoices"], "sales_total": fig["sales_total"],
        "by_method": fig["by_method"], "counted_cash": shift.counted_cash, "notes": shift.notes,
        "cash_outs": _cash_outs(db, shift),
    }
    if owner:
        slip.update(opening_cash=shift.opening_cash, expected_cash=shift.expected_cash, difference=shift.difference,
                    difference_reason=shift.difference_reason, cash_sales=fig["cash_sales"], cash_refunds=fig["cash_refunds"],
                    by_person=_by_person(db, shift), cash_out_requests=_all_requests(db, shift))
    return slip


def _out(db: Session, shift: Shift, user: User, with_figures: bool = True) -> dict:
    owner = can_see_expected_cash(user)
    data = {
        "id": shift.id,
        "branch_id": shift.branch_id,
        "branch_name_en": shift.branch.name_en if shift.branch else "",
        "branch_name_ar": shift.branch.name_ar if shift.branch else "",
        "status": shift.status,
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else None,
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None,
        "opened_by": _name(shift.opener),
        "closed_by": _name(shift.closer),
        "can_close": can_close_shift(user) and shift.status == "open",
        "notes": shift.notes,
        "responsible": _name(next((m.user for m in shift.members if m.is_responsible), shift.opener)),
        "members": [
            {"id": m.user_id, "name": _name(m.user), "role": m.user.role if m.user else "", "is_responsible": bool(m.is_responsible)}
            for m in shift.members
        ],
        "locked": shift.status == "closed",
        "handovers": [_handover_out(h, owner) for h in _handovers(db, shift)],
        "can_reopen": owner and shift.status == "closed",
    }
    if can_see_shift_figures(user) and with_figures:
        fig = _figures(db, shift)
        if not owner:
            for k in ("expected_cash", "cash_sales", "cash_refunds", "cash_expenses", "cash_supplier_payments"):
                fig.pop(k, None)  # the drawer is counted blind
        data["figures"] = fig
    if owner and with_figures:
        data["by_person"] = _by_person(db, shift)
    if (can_close_shift(user) and with_figures) or owner:
        data["cash_outs"] = _cash_outs(db, shift)
    if with_figures and shift.status == "open":
        data["cash_out_requests"] = _requests_out(db, shift, user)
        data["cash_out_threshold"] = money_float(_cash_out_threshold(db))
    if owner:
        data["opening_cash"] = shift.opening_cash
        data["expected_cash"] = shift.expected_cash
        data["counted_cash"] = shift.counted_cash
        data["difference"] = shift.difference
        data["difference_reason"] = shift.difference_reason
        data["reopen_reason"] = shift.reopen_reason
        data["reopened_at"] = shift.reopened_at.isoformat() if shift.reopened_at else None
    return data


@router.get("/api/shifts/current")
def current_shift(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    bid = _branch_for(current_user, branch_id, db)
    shift = (
        db.query(Shift).options(joinedload(Shift.branch), joinedload(Shift.opener), joinedload(Shift.closer), joinedload(Shift.members).joinedload(ShiftMember.user))
        .filter(Shift.branch_id == bid, Shift.status == "open").first()
    )
    return {"branch_id": bid, "shift": _out(db, shift, current_user) if shift else None,
            "can_open": can_close_shift(current_user)}


@router.post("/api/shifts/open")
def open_shift(
    payload: ShiftOpen,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not can_close_shift(current_user):
        raise HTTPException(status_code=403, detail="Permission denied. You do not have permission to open a shift.")
    bid = _branch_for(current_user, payload.branch_id, db)
    with WRITE_LOCK:
        # WRITE_LOCK only covers one process; on PostgreSQL with several workers two opens could both pass the
        # "no open shift" check, so serialize per branch with a transaction-scoped advisory lock too.
        pg_serialize(db, f"shift-open:{bid}")
        if db.query(Shift.id).filter(Shift.branch_id == bid, Shift.status == "open").first():
            raise HTTPException(status_code=400, detail="This branch already has an open shift.")
        member_ids = list(dict.fromkeys([current_user.id] + list(payload.member_ids)))
        staff = db.query(User).filter(User.id.in_(member_ids)).all()
        if len(staff) != len(member_ids):
            raise HTTPException(status_code=400, detail="Unknown staff member.")
        for u in staff:
            if not u.is_active:
                raise HTTPException(status_code=400, detail=f"{u.username} is deactivated.")
            if u.branch_id and u.branch_id != bid:
                raise HTTPException(status_code=400, detail=f"{u.username} belongs to another branch.")
        busy = (
            db.query(ShiftMember, Shift).join(Shift, Shift.id == ShiftMember.shift_id)
            .filter(Shift.status == "open", ShiftMember.user_id.in_(member_ids)).first()
        )
        if busy:
            who = db.query(User).filter(User.id == busy[0].user_id).first()
            raise HTTPException(status_code=400, detail=f"{who.username} is already in an open shift.")
        shift = Shift(branch_id=bid, opened_by=current_user.id, opened_session_id=current_session_id(), opened_at=clock.now(),
                      opening_cash=money_float(D(payload.opening_cash)), status="open")
        shift.members = [ShiftMember(user_id=u.id, is_responsible=(u.id == current_user.id)) for u in staff]
        db.add(shift)
        db.flush()
        log_audit(db, "SHIFT_OPENED", "shift", str(shift.id), f"Opening cash {shift.opening_cash:.2f}, staff {len(shift.members)}", user=current_user)
        db.commit()
    db.refresh(shift)
    return _out(db, shift, current_user)


@router.post("/api/shifts/{shift_id}/close")
def close_shift(
    shift_id: int,
    payload: ShiftClose,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not can_close_shift(current_user):
        raise HTTPException(status_code=403, detail="You are not allowed to close the shift.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise HTTPException(status_code=404, detail="Shift not found.")
        if current_user.role != "admin" and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="This shift belongs to another branch.")
        if shift.status != "open":
            # The same closer sending the same count again within seconds is a double-click: show the slip again.
            if (shift.closed_by == current_user.id and shift.closed_at and shift.closed_at >= window_start()
                    and abs(float(shift.counted_cash or 0) - float(payload.counted_cash)) < 0.005):
                return _closed_view(db, shift, current_user, [])
            raise HTTPException(status_code=400, detail="This shift is already closed.")
        shift.closed_at = clock.now()
        fig = _figures(db, shift)
        counted = D(payload.counted_cash)
        expected = D(fig["expected_cash"])
        shift.expected_cash = money_float(expected)
        shift.counted_cash = money_float(counted)
        diff = money_float(money_round(counted - expected))
        reason = payload.difference_reason.strip()
        if abs(diff) >= 0.01 and len(reason) < 3:
            db.rollback()
            raise HTTPException(status_code=409, detail="reason_required: the drawer does not match, write the reason.")
        shift.difference = diff
        shift.difference_reason = reason
        shift.closed_by = current_user.id
        shift.closed_session_id = current_session_id()
        shift.status = "closed"
        shift.notes = payload.notes.strip()
        for pend in db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id, CashOutRequest.status == "pending").all():
            pend.status = "expired"
            pend.decided_at = clock.now()
            log_audit(db, "SHIFT_CASH_OUT_REQUEST_EXPIRED", "cash_out_request", str(pend.id),
                      f"Shift {shift.id} closed while {pend.amount:.2f} EGP ({pend.description}) was still waiting. It was not counted as paid out.",
                      user=current_user, severity="warning")
        ended: list = []
        if shared_mode_on(db):
            # the work day of the other members ends with the shift; the person closing keeps their own session
            ids = [m.user_id for m in shift.members if m.user_id != current_user.id]
            if ids:
                for ws in db.query(WorkSession).filter(WorkSession.user_id.in_(ids), WorkSession.status == "open").all():
                    close_session(db, ws, "shift_close", actor=current_user)
                    ended.append(_name(ws.user) if getattr(ws, "user", None) else _name(db.query(User).get(ws.user_id)))
        log_audit(db, "SHIFT_CLOSED", "shift", str(shift.id),
                  f"Expected {shift.expected_cash:.2f}, counted {shift.counted_cash:.2f}, difference {shift.difference:.2f}. Reason: {reason}",
                  user=current_user, severity="warning" if abs(shift.difference) >= 0.01 else "info")
        db.commit()
    db.refresh(shift)
    return _closed_view(db, shift, current_user, ended, fig)


def _closed_view(db, shift, current_user, ended, fig=None):
    fig = fig or _figures(db, shift)
    out = _out(db, shift, current_user)
    owner = can_see_expected_cash(current_user)
    slip = _slip(db, shift, fig, _name(current_user), owner)
    if owner:  # the owner's copy carries the expected cash and the variance; the closer's copy never does
        return {**out, "slip": slip, "sessions_ended": ended}
    return {"id": shift.id, "status": "closed", "closed_at": out["closed_at"], "invoices": fig["invoices"], "slip": slip, "sessions_ended": ended}


@router.get("/api/shifts/{shift_id}/summary")
def shift_summary(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner only: the printable close summary of a closed shift, with per-person drawer movements and cash-out requests."""
    if not can_see_expected_cash(current_user):
        raise HTTPException(status_code=403, detail="Only the owner can print the full shift summary.")
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found.")
    if shift.status != "closed":
        raise HTTPException(status_code=400, detail="The shift is still open.")
    return _slip(db, shift, _figures(db, shift), _name(shift.closer), True)


def _correction_out(c: ShiftCorrection) -> dict:
    return {
        "id": c.id,
        "shift_id": c.shift_id,
        "correction_type": c.correction_type,
        "adjustment_amount": money_float(D(c.adjustment_amount)),
        "reason": c.reason,
        "created_by": _name(c.creator),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("/api/shifts/{shift_id}/corrections")
def list_shift_corrections(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Corrections recorded on a shift, newest first, with their net effect on the drawer."""
    if not can_see_shift_figures(current_user):
        raise HTTPException(status_code=403, detail="You are not allowed to see shift corrections.")
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found.")
    if current_user.role != "admin" and current_user.branch_id and shift.branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="This shift belongs to another branch.")
    rows = (
        db.query(ShiftCorrection)
        .options(joinedload(ShiftCorrection.creator))
        .filter(ShiftCorrection.shift_id == shift.id)
        .order_by(ShiftCorrection.created_at.desc(), ShiftCorrection.id.desc())
        .all()
    )
    net = sum((D(r.adjustment_amount) for r in rows), D(0))
    return {
        "shift_id": shift.id,
        "status": shift.status,
        "count": len(rows),
        "net_adjustment": money_float(net),
        "corrections": [_correction_out(r) for r in rows],
    }


@router.post("/api/shifts/{shift_id}/corrections")
def add_shift_correction(
    shift_id: int,
    payload: ShiftCorrectionIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Owner only: record an administrative correction on a closed shift.

    The shift's expected/counted/difference figures are never rewritten; the correction is an extra line so the
    books can be explained later without reopening the shift (a reopen unlocks the drawer and clears the count).
    """
    if not can_see_expected_cash(current_user):
        raise HTTPException(status_code=403, detail="Only the owner can record corrections on a closed shift.")
    kind = (payload.correction_type or "cash_adjustment").strip()
    if kind not in CORRECTION_TYPES:
        raise HTTPException(status_code=400, detail=f"Unknown correction type. Use one of: {', '.join(sorted(CORRECTION_TYPES))}.")
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="A correction needs a reason (at least 3 characters).")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise HTTPException(status_code=404, detail="Shift not found.")
        if shift.status != "closed":
            raise HTTPException(status_code=400, detail="Corrections apply to closed shifts only. Close the shift first.")
        amount = money_float(D(payload.adjustment_amount))
        correction = ShiftCorrection(
            shift_id=shift.id,
            branch_id=shift.branch_id,
            correction_type=kind,
            adjustment_amount=amount,
            reason=reason,
            created_by=current_user.id,
            created_at=clock.now(),
        )
        db.add(correction)
        db.flush()
        log_audit(
            db,
            "SHIFT_CORRECTION_ADDED",
            "shift",
            str(shift.id),
            f"{kind} {amount:+.2f} EGP on closed shift #{shift.id}: {reason}. "
            f"Shift figures unchanged (expected {shift.expected_cash}, counted {shift.counted_cash}, difference {shift.difference}).",
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(correction)
    return _correction_out(correction)


@router.get("/api/shifts")
def list_shifts(
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(Shift).options(joinedload(Shift.branch), joinedload(Shift.opener), joinedload(Shift.closer), joinedload(Shift.members).joinedload(ShiftMember.user))
    if current_user.role != "admin" and current_user.branch_id:
        q = q.filter(Shift.branch_id == current_user.branch_id)
    elif branch_id:
        q = q.filter(Shift.branch_id == branch_id)
    rows = q.order_by(Shift.opened_at.desc()).limit(limit).all()
    return [_out(db, s, current_user, with_figures=False) for s in rows]


@router.post("/api/shifts/{shift_id}/reopen")
def reopen_shift(
    shift_id: int,
    payload: ShiftReopen,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A closed shift is locked. Only the owner can reopen it, with a written reason that is logged."""
    if not can_see_expected_cash(current_user):
        raise HTTPException(status_code=403, detail="Only the owner can reopen a closed shift.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise HTTPException(status_code=404, detail="Shift not found.")
        pg_serialize(db, f"shift-open:{shift.branch_id}")  # same key as open_shift: a reopen races an open of the same branch
        if shift.status != "closed":
            raise HTTPException(status_code=400, detail="This shift is not closed.")
        if db.query(Shift.id).filter(Shift.branch_id == shift.branch_id, Shift.status == "open").first():
            raise HTTPException(status_code=400, detail="Another shift is open in this branch. Close it first.")
        busy = (
            db.query(ShiftMember).join(Shift, Shift.id == ShiftMember.shift_id)
            .filter(Shift.status == "open", ShiftMember.user_id.in_([m.user_id for m in shift.members] or [0])).first()
        )
        if busy:
            raise HTTPException(status_code=400, detail="A member of this shift is already in another open shift.")
        before = f"expected {shift.expected_cash}, counted {shift.counted_cash}, difference {shift.difference}"
        shift.status = "open"
        shift.closed_at = None
        shift.closed_by = None
        shift.expected_cash = shift.counted_cash = shift.difference = None
        shift.reopened_by = current_user.id
        shift.reopened_at = clock.now()
        shift.reopen_reason = payload.reason.strip()
        log_audit(db, "SHIFT_REOPENED", "shift", str(shift.id), f"Reason: {shift.reopen_reason}. Was: {before}",
                  user=current_user, severity="warning")
        db.commit()
    db.refresh(shift)
    return _out(db, shift, current_user)


@router.post("/api/shifts/{shift_id}/handover")
def handover_shift(
    shift_id: int,
    payload: ShiftHandoverIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hand the drawer to the next person without closing the shift. The outgoing person counts blind."""
    if not can_close_shift(current_user):
        raise HTTPException(status_code=403, detail="You are not allowed to hand over the drawer.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise HTTPException(status_code=404, detail="Shift not found.")
        if current_user.role != "admin" and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="This shift belongs to another branch.")
        if shift.status != "open":
            raise HTTPException(status_code=400, detail="This shift is closed.")
        responsible = next((m for m in shift.members if m.is_responsible), None)
        if current_user.role != "admin" and (not responsible or responsible.user_id != current_user.id):
            raise HTTPException(status_code=403, detail="Only the person responsible for the drawer can hand it over.")
        if payload.to_user_id == current_user.id:
            raise HTTPException(status_code=400, detail="Choose another person to take the drawer.")
        nxt = db.query(User).filter(User.id == payload.to_user_id).first()
        if not nxt or not nxt.is_active:
            raise HTTPException(status_code=400, detail="Unknown or deactivated staff member.")
        if nxt.branch_id and nxt.branch_id != shift.branch_id:
            raise HTTPException(status_code=400, detail=f"{nxt.username} belongs to another branch.")
        if not can_close_shift(nxt):
            raise HTTPException(status_code=400, detail=f"{nxt.username} cannot be responsible for the drawer.")
        other = (db.query(ShiftMember).join(Shift, Shift.id == ShiftMember.shift_id)
                 .filter(Shift.status == "open", Shift.id != shift.id, ShiftMember.user_id == nxt.id).first())
        if other:
            raise HTTPException(status_code=400, detail=f"{nxt.username} is already in another open shift.")
        expected = D(_figures(db, shift)["expected_cash"])
        counted = D(payload.counted_cash)
        diff = money_float(money_round(counted - expected))
        reason = payload.difference_reason.strip()
        if abs(diff) >= 0.01 and len(reason) < 3:
            raise HTTPException(status_code=409, detail="reason_required: the drawer does not match, write the reason.")
        who = current_user.id
        row = ShiftHandover(shift_id=shift.id, from_user_id=who, to_user_id=nxt.id,
                            counted_cash=money_float(counted), expected_cash=money_float(expected),
                            difference=diff, reason=reason, notes=payload.notes.strip(), created_at=clock.now())
        db.add(row)
        for m in shift.members:
            m.is_responsible = False
        target = next((m for m in shift.members if m.user_id == nxt.id), None)
        if target:
            target.is_responsible = True
        else:
            shift.members.append(ShiftMember(user_id=nxt.id, is_responsible=True))
        db.flush()
        log_audit(db, "SHIFT_HANDOVER", "shift", str(shift.id),
                  f"Drawer handed from user {who} to {nxt.id}. Expected {row.expected_cash:.2f}, counted {row.counted_cash:.2f}, "
                  f"difference {diff:.2f}. Reason: {reason}",
                  user=current_user, severity="warning" if abs(diff) >= 0.01 else "info")
        db.commit()
    db.refresh(shift)
    out = _out(db, shift, current_user)
    if not can_see_expected_cash(current_user):
        return {"id": shift.id, "status": "open", "handed_over_to": _name(nxt), "responsible": out["responsible"]}
    return out


@router.post("/api/shifts/{shift_id}/cash-out")
def shift_cash_out(
    shift_id: int,
    payload: ShiftCashOut,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record money paid out of the drawer. It lowers the expected cash, so the closing count does not show a shortage."""
    if not can_manage_drawer(current_user):
        raise HTTPException(status_code=403, detail="You are not allowed to record drawer payments.")
    if payload.category not in CASH_OUT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Unknown category.")
    amount = money_round(D(payload.amount))  # what is stored is what is compared with the limit
    if amount < Decimal("0.01"):
        raise HTTPException(status_code=400, detail="Amount must be at least 0.01.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise HTTPException(status_code=404, detail="Shift not found.")
        if current_user.role != "admin" and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="This shift belongs to another branch.")
        if shift.status != "open":
            raise HTTPException(status_code=400, detail="This shift is already closed.")
        pg_serialize(db, f"cashout:{shift.id}")
        limit = _cash_out_threshold(db)
        since = window_start()
        dup_exp = (db.query(Expense)
                   .filter(Expense.branch_id == shift.branch_id, Expense.category == payload.category, Expense.description == payload.description.strip(),
                           Expense.amount == money_float(amount), Expense.reference_no == payload.reference_no.strip(),
                           Expense.recorded_by == current_user.id, Expense.payment_method == "cash", Expense.created_at >= since).first())
        if dup_exp:  # double-click or retry: report the cash-out the first request recorded
            return {"id": dup_exp.id, "amount": dup_exp.amount, "cash_outs": _cash_outs(db, shift), "requests": _requests_out(db, shift, current_user)}
        # The limit counts what this person already took out in this shift (paid or waiting), so a big payout
        # cannot be split into small ones. Voided cash-outs and cancelled or rejected requests no longer count.
        already = Decimal("0")
        if limit > 0 and not can_see_expected_cash(current_user):
            already = sum((D(e.amount) for e in db.query(Expense).filter(
                Expense.branch_id == shift.branch_id, Expense.recorded_by == current_user.id, Expense.payment_method == "cash",
                Expense.category != "supplier_payment", Expense.created_at >= shift.opened_at).all()), Decimal("0"))
            already += sum((D(r.amount) for r in db.query(CashOutRequest).filter(
                CashOutRequest.shift_id == shift.id, CashOutRequest.requested_by == current_user.id,
                CashOutRequest.status == "pending").all()), Decimal("0"))
        if limit > 0 and not can_see_expected_cash(current_user) and already + amount > limit:
            dup_req = (db.query(CashOutRequest)
                       .filter(CashOutRequest.shift_id == shift.id, CashOutRequest.requested_by == current_user.id, CashOutRequest.status == "pending",
                               CashOutRequest.category == payload.category, CashOutRequest.description == payload.description.strip(),
                               CashOutRequest.amount == money_float(amount), CashOutRequest.reference_no == payload.reference_no.strip(),
                               CashOutRequest.created_at >= since).first())
            if dup_req:
                return {"pending": True, "request_id": dup_req.id, "amount": dup_req.amount, "threshold": money_float(limit),
                        "cash_outs": _cash_outs(db, shift), "requests": _requests_out(db, shift, current_user)}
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
                    "cash_outs": _cash_outs(db, shift), "requests": _requests_out(db, shift, current_user)}
        exp = Expense(branch_id=shift.branch_id, category=payload.category, description=payload.description.strip(),
                      amount=money_float(amount), payment_method="cash", reference_no=payload.reference_no.strip(),
                      recorded_by=current_user.id, session_id=current_session_id(), created_at=clock.now())
        db.add(exp)
        db.flush()
        log_audit(db, "SHIFT_CASH_OUT", "expense", str(exp.id),
                  f"Shift {shift.id}: {exp.category} {exp.amount:.2f} EGP, {exp.description}, receipt {exp.reference_no or 'none'}",
                  user=current_user, severity="warning" if not exp.reference_no else "info")
        db.commit()
    return {"id": exp.id, "amount": exp.amount, "cash_outs": _cash_outs(db, shift), "requests": _requests_out(db, shift, current_user)}


@router.delete("/api/shifts/{shift_id}/cash-out/{expense_id}")
def shift_cash_out_void(
    shift_id: int,
    expense_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The person who recorded a drawer payment (or the owner) can cancel it while the shift is still open."""
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        exp = db.query(Expense).filter(Expense.id == expense_id).first()
        if not shift or not exp or exp.branch_id != shift.branch_id:
            raise HTTPException(status_code=404, detail="Record not found.")
        if shift.status != "open":
            raise HTTPException(status_code=400, detail="This shift is already closed.")
        if not (can_see_expected_cash(current_user) or (can_close_shift(current_user) and exp.recorded_by == current_user.id)):
            raise HTTPException(status_code=403, detail="Only the person who recorded it or the owner can cancel it.")
        if exp.category == "supplier_payment" or exp.payment_method != "cash" or exp.created_at < shift.opened_at:
            raise HTTPException(status_code=400, detail="This record does not belong to the open shift.")
        log_audit(db, "SHIFT_CASH_OUT_VOIDED", "expense", str(exp.id), f"Shift {shift.id}: {exp.description} {exp.amount:.2f} EGP",
                  user=current_user, severity="warning")
        # an approved request must not keep pointing at a payment that no longer exists
        db.query(CashOutRequest).filter(CashOutRequest.expense_id == exp.id).update({"expense_id": None})
        db.delete(exp)
        db.commit()
    return {"ok": True}


class CashOutDecision(BaseModel):
    note: str = Field(default="", max_length=255)


class CashOutReject(BaseModel):
    note: str = Field(min_length=3, max_length=255)


def _load_request(db: Session, request_id: int) -> CashOutRequest:
    req = db.query(CashOutRequest).filter(CashOutRequest.id == request_id).with_for_update().first()
    if not req:
        raise HTTPException(status_code=404, detail="Request not found.")
    return req


@router.get("/api/shifts/{shift_id}/cash-out-requests")
def list_cash_out_requests(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found.")
    if current_user.role != "admin" and current_user.branch_id and shift.branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="This shift belongs to another branch.")
    return _requests_out(db, shift, current_user)


@router.post("/api/cash-out-requests/{request_id}/approve")
def approve_cash_out(request_id: int, payload: Optional[CashOutDecision] = None, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    if not can_see_expected_cash(current_user):
        raise HTTPException(status_code=403, detail="Only the owner approves drawer payments.")
    with WRITE_LOCK:
        req = _load_request(db, request_id)
        if req.status != "pending":
            raise HTTPException(status_code=400, detail="This request was already decided.")
        shift = db.query(Shift).filter(Shift.id == req.shift_id).with_for_update().first()
        if not shift or shift.status != "open":
            raise HTTPException(status_code=400, detail="The shift is closed, the request can not be approved.")
        exp = Expense(branch_id=req.branch_id, category=req.category, description=req.description, amount=req.amount,
                      payment_method="cash", reference_no=req.reference_no or "", recorded_by=req.requested_by,
                      session_id=req.session_id, created_at=clock.now())
        db.add(exp)
        db.flush()
        req.status, req.decided_by, req.decided_at, req.expense_id = "approved", current_user.id, clock.now(), exp.id
        req.decision_note = (payload.note if payload else "").strip()
        log_audit(db, "SHIFT_CASH_OUT_APPROVED", "cash_out_request", str(req.id),
                  f"Shift {shift.id}: owner approved {req.amount:.2f} EGP ({req.description}), expense {exp.id}.", user=current_user)
        db.commit()
    return {"id": req.id, "status": req.status, "expense_id": exp.id, "cash_outs": _cash_outs(db, shift), "requests": _requests_out(db, shift, current_user)}


@router.post("/api/cash-out-requests/{request_id}/reject")
def reject_cash_out(request_id: int, payload: CashOutReject, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    if not can_see_expected_cash(current_user):
        raise HTTPException(status_code=403, detail="Only the owner decides on drawer payments.")
    with WRITE_LOCK:
        req = _load_request(db, request_id)
        if req.status != "pending":
            raise HTTPException(status_code=400, detail="This request was already decided.")
        req.status, req.decided_by, req.decided_at, req.decision_note = "rejected", current_user.id, clock.now(), payload.note.strip()
        log_audit(db, "SHIFT_CASH_OUT_REJECTED", "cash_out_request", str(req.id),
                  f"Owner rejected {req.amount:.2f} EGP ({req.description}): {req.decision_note}", user=current_user, severity="warning")
        db.commit()
    shift = db.query(Shift).filter(Shift.id == req.shift_id).first()
    return {"id": req.id, "status": req.status, "requests": _requests_out(db, shift, current_user)}


@router.delete("/api/cash-out-requests/{request_id}")
def cancel_cash_out_request(request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    with WRITE_LOCK:
        req = _load_request(db, request_id)
        if req.requested_by != current_user.id and not can_see_expected_cash(current_user):
            raise HTTPException(status_code=403, detail="Only the person who asked or the owner can cancel it.")
        if req.status != "pending":
            raise HTTPException(status_code=400, detail="This request was already decided.")
        req.status, req.decided_by, req.decided_at = "cancelled", current_user.id, clock.now()
        log_audit(db, "SHIFT_CASH_OUT_REQUEST_CANCELLED", "cash_out_request", str(req.id),
                  f"{req.amount:.2f} EGP ({req.description}) request cancelled.", user=current_user)
        db.commit()
    return {"ok": True}
