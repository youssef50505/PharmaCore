"""HTTP routes for held invoices: a cart parked at the till. The logic lives in `held_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import get_current_user, in_own_branch, require_roles
from app.models import HeldInvoice, User
from app.modules.pos import held_service
from app.modules.pos.shift_lifecycle import open_shift_for
from app.schemas import HeldDiscardIn, SaleCreate

router = APIRouter()

TILL_ROLES = ["admin", "pharmacist", "cashier", "shift_manager"]


@router.post("/api/held-invoices")
def hold_invoice(payload: SaleCreate, db: Session = Depends(get_db),
                 current_user: User = Depends(require_roles(TILL_ROLES))):
    return held_service.hold(db=db, payload=payload, user=current_user)


@router.get("/api/held-invoices")
def list_held_invoices(branch_id: Optional[int] = Query(default=None), shift_id: Optional[int] = Query(default=None),
                       db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return held_service.list_held(db=db, user=current_user, branch_id=branch_id, shift_id=shift_id)


@router.post("/api/held-invoices/{held_id}/resume")
def resume_held_invoice(held_id: int, db: Session = Depends(get_db),
                        current_user: User = Depends(require_roles(TILL_ROLES))):
    """Hand the cart back to the till. The sale that follows needs a drawer, so a resume needs one too: without it the
    cart would be marked resumed and the sale refused, and a parked cart would be lost."""
    row = db.get(HeldInvoice, held_id)
    if row is not None and in_own_branch(current_user, row.branch_id):
        try:
            open_shift_for(db, row.branch_id, current_user, lock=True)  # the same row lock a sale takes, so a close cannot slip in
        except ApiError as exc:
            if exc.code == "shift_required":
                raise ApiError(409, "shift_required", "Open a shift for this branch before resuming a held invoice.")
            raise
    return held_service.resume(db=db, held_id=held_id, user=current_user)


@router.post("/api/held-invoices/{held_id}/discard")
def discard_held_invoice(held_id: int, payload: HeldDiscardIn, db: Session = Depends(get_db),
                         current_user: User = Depends(require_roles(TILL_ROLES))):
    return held_service.discard(db=db, held_id=held_id, reason=payload.reason, user=current_user)
