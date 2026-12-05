"""Sign-in, password change and the current user. The work lives in auth_service.py."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.modules.auth.auth_service import (  # noqa: F401  (kept importable from the router)
    FAILED_LOGIN_NOTE_CAP,
    FAILED_LOGIN_NOTE_WINDOW,
    change_own_password,
    login_user,
    me_payload,
)
from app.schemas import ChangePasswordRequest, LoginRequest

router = APIRouter()


@router.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    return login_user(payload, request, db)


@router.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Any signed-in user changes his own password. Needs the current one."""
    return change_own_password(payload, request, db, current_user)


@router.get("/api/auth/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return me_payload(current_user, db)
