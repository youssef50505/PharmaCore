"""HTTP routes for held invoices: a cart parked at the till. The logic lives in `held_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.pos import held_service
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
    held_service.open_drawer_for_resume(db, held_id, current_user)
    return held_service.resume(db=db, held_id=held_id, user=current_user)


@router.post("/api/held-invoices/{held_id}/discard")
def discard_held_invoice(held_id: int, payload: HeldDiscardIn, db: Session = Depends(get_db),
                         current_user: User = Depends(require_roles(TILL_ROLES))):
    return held_service.discard(db=db, held_id=held_id, reason=payload.reason, user=current_user)
