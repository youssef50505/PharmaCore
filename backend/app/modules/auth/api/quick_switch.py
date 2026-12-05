"""Quick user switch for a shared pharmacy computer: PIN storage and switching without leaving the app."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, get_current_user_even_if_locked
from app.models import User
from app.modules.auth.quick_switch_service import (
    PinSet,
    SwitchRequest,
    reset_pin_flow,
    set_pin_flow,
    switch_roster_view,
    switch_user_flow,
)

router = APIRouter()


@router.put("/api/auth/pin")
def set_pin(payload: PinSet, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Set or change my own PIN. Needs the account password."""
    return set_pin_flow(payload, request, db, current_user)


@router.delete("/api/auth/pin/{user_id}")
def reset_pin(user_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner clears an employee PIN (forgotten or suspected)."""
    return reset_pin_flow(user_id, request, db, current_user)


@router.get("/api/auth/switch-roster")
def switch_roster(db: Session = Depends(get_db), current_user: User = Depends(get_current_user_even_if_locked)):
    """People who can be picked on the switch screen: active users of my branch (owner sees all). No secrets."""
    return switch_roster_view(db, current_user)


@router.post("/api/auth/switch")
def switch_user(payload: SwitchRequest, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user_even_if_locked)):
    """Become another employee on this device with a PIN (or password) without a full logout."""
    return switch_user_flow(payload, request, db, current_user)
