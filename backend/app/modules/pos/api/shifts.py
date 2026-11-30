"""Shifts and the cash drawer: HTTP routes only.

The rules live in `app.modules.pos.shift_lifecycle` and `app.modules.pos.cash_out`; the figures in
`app.modules.pos.shift_read_model`. See docs/architecture/shifts-and-drawer.md.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.modules.pos import cash_out as cash_out_service
from app.modules.pos import shift_lifecycle
from app.modules.pos.schemas import CashOutDecision, CashOutReject, ShiftCashOut, ShiftCorrectionIn
from app.modules.pos.shift_read_model import (  # noqa: F401  (names other modules and tests import from here)
    CASH_OUT_CATEGORIES, CORRECTION_TYPES, DEFAULT_CASH_OUT_THRESHOLD, cash_out_threshold as _cash_out_threshold,
    person_name as _name, shift_figures as _figures,
)
from app.schemas import RegisterIn, ShiftClose, ShiftHandoverIn, ShiftOpen, ShiftReopen

router = APIRouter()


@router.get("/api/shifts/current")
def current_shift(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return shift_lifecycle.current_shift(db, current_user, branch_id)


@router.post("/api/shifts/open")
def open_shift(
    payload: ShiftOpen,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return shift_lifecycle.open_shift(db, current_user, payload)


@router.post("/api/shifts/{shift_id}/close")
def close_shift(
    shift_id: int,
    payload: ShiftClose,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return shift_lifecycle.close_shift(db, current_user, shift_id, payload)


@router.get("/api/shifts/{shift_id}/summary")
def shift_summary(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner only: the printable close summary of a closed shift, with per-person drawer movements and cash-out requests."""
    return shift_lifecycle.shift_summary(db, current_user, shift_id)


@router.get("/api/shifts/{shift_id}/corrections")
def list_shift_corrections(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Corrections recorded on a shift, newest first, with their net effect on the drawer."""
    return shift_lifecycle.list_shift_corrections(db, current_user, shift_id)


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
    return shift_lifecycle.add_shift_correction(db, current_user, shift_id, payload)


@router.get("/api/shifts")
def list_shifts(
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return shift_lifecycle.list_shifts(db, current_user, branch_id, limit)


@router.post("/api/shifts/{shift_id}/reopen")
def reopen_shift(
    shift_id: int,
    payload: ShiftReopen,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A closed shift is locked. Only the owner can reopen it, with a written reason that is logged."""
    return shift_lifecycle.reopen_shift(db, current_user, shift_id, payload)


@router.post("/api/shifts/{shift_id}/handover")
def handover_shift(
    shift_id: int,
    payload: ShiftHandoverIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hand the drawer to the next person without closing the shift. The outgoing person counts blind."""
    return shift_lifecycle.handover_shift(db, current_user, shift_id, payload)


@router.post("/api/shifts/{shift_id}/cash-out")
def shift_cash_out(
    shift_id: int,
    payload: ShiftCashOut,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Record money paid out of the drawer. It lowers the expected cash, so the closing count does not show a shortage."""
    return cash_out_service.shift_cash_out(db, current_user, shift_id, payload)


@router.delete("/api/shifts/{shift_id}/cash-out/{expense_id}")
def shift_cash_out_void(
    shift_id: int,
    expense_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The person who recorded a drawer payment (or the owner) can cancel it while the shift is still open."""
    return cash_out_service.shift_cash_out_void(db, current_user, shift_id, expense_id)


@router.get("/api/shifts/{shift_id}/cash-out-requests")
def list_cash_out_requests(shift_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return cash_out_service.list_cash_out_requests(db, current_user, shift_id)


@router.post("/api/cash-out-requests/{request_id}/approve")
def approve_cash_out(request_id: int, payload: Optional[CashOutDecision] = None, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    return cash_out_service.approve_cash_out(db, current_user, request_id, payload)


@router.post("/api/cash-out-requests/{request_id}/reject")
def reject_cash_out(request_id: int, payload: CashOutReject, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    return cash_out_service.reject_cash_out(db, current_user, request_id, payload)


@router.delete("/api/cash-out-requests/{request_id}")
def cancel_cash_out_request(request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return cash_out_service.cancel_cash_out_request(db, current_user, request_id)


@router.get("/api/registers")
def list_registers(branch_id: Optional[int] = Query(default=None), db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """The cash drawers of a branch, with the shift open on each one. A branch that never added a drawer has
    one called "Main", created on first use."""
    return shift_lifecycle.list_registers(db, current_user, branch_id)


@router.post("/api/registers")
def create_register(payload: RegisterIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner only: add a drawer to a branch. A branch that runs two counters adds a second one and opens a
    shift on each; a single-drawer branch never needs this."""
    return shift_lifecycle.create_register(db, current_user, payload)
