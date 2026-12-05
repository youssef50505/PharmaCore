"""Shared-device work sessions API (lane A). See docs/shared-device-sessions-contract.md."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.core.security import get_current_user
from app.modules.auth.sessions_service import (
    LockIn,
    UnlockIn,
    current_sessions,
    heartbeat_view,
    list_sessions_view,
    lock_session,
    logout_flow,
    unlock_session,
)

router = APIRouter()


@router.post("/api/auth/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    """Ends the caller's work session. Accepts a token whose session already ended (second call is a no-op)."""
    return logout_flow(request, db)


@router.post("/api/sessions/heartbeat")
def heartbeat(request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return heartbeat_view(request, db, current_user)


@router.post("/api/sessions/lock")
def lock(payload: LockIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return lock_session(payload, request, db, current_user)


@router.post("/api/sessions/unlock")
def unlock(payload: UnlockIn, request: Request, db: Session = Depends(get_db)):
    """The same person unlocks with a locked (or closed) session's token + password/PIN and gets a new session."""
    return unlock_session(payload, request, db)


@router.get("/api/sessions/current")
def current(request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return current_sessions(request, db, current_user)


@router.get("/api/sessions")
def list_sessions(
    user_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_sessions_view(user_id, date_from, date_to, limit, offset, db, current_user)
