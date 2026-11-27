import sys
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK, get_db
from app.models import Notification, User
from app.core.permissions import permissions_for
from app.schemas import ChangePasswordRequest, LoginRequest
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    check_login_rate_limit,
    check_login_throttles,
    clear_failed_logins,
    clear_login_throttles,
    create_access_token,
    get_current_user,
    hash_password,
    log_audit,
    login_keys,
    needs_rehash,
    record_failed_login,
    record_failed_logins,
    verify_password,
)
from app.shared.services import get_settings_dict
from app.modules.auth.sessions import device_id_of, login_session, shared_mode_on

router = APIRouter()

FAILED_LOGIN_NOTE_WINDOW = timedelta(minutes=15)
FAILED_LOGIN_NOTE_CAP = 20  # per window, across all usernames, so spraying names cannot flood the bell


def _verify_password(password: str, stored_hash: str) -> bool:
    """Delegate through core.verify_password if tests monkeypatch app.api.core.verify_password."""
    core_mod = sys.modules.get(f"{__package__}.core")
    fn = getattr(core_mod, "verify_password", verify_password) if core_mod is not None else verify_password
    return fn(password, stored_hash)


def _notify_failed_login(db: Session, uname: str) -> None:
    """One owner notification per username per window, and a global cap per window.
    Every failure is still written to the audit log; this only keeps the bell readable."""
    since = clock.now() - FAILED_LOGIN_NOTE_WINDOW
    base = db.query(Notification).filter(
        Notification.category == "security",
        Notification.created_at >= since,
        Notification.title_en == "Failed Login Attempt",
    )
    msg = f"Failed authentication attempt for username '{uname}'."
    if base.filter(Notification.message_en == msg).first() is not None:
        return
    if base.count() >= FAILED_LOGIN_NOTE_CAP:
        return
    db.add(
        Notification(
            title_en="Failed Login Attempt",
            title_ar="محاولة تسجيل دخول فاشلة",
            message_en=msg,
            message_ar=f"فشلت محاولة تسجيل الدخول لاسم المستخدم '{uname}'.",
            category="security",
            severity="warning",
        )
    )


@router.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    uname = payload.username.strip()
    rate_keys = login_keys(uname, request)
    check_login_throttles(rate_keys)

    user = db.query(User).filter(User.username == uname).first()
    # Verify against the dummy hash for unknown usernames, so both paths cost the same
    # work and response time cannot reveal whether a username exists.
    password_ok = _verify_password(payload.password, user.password_hash if user else DUMMY_PASSWORD_HASH)
    if user is None or not password_ok:
        record_failed_logins(rate_keys)
        log_audit(
            db,
            action="LOGIN_FAILED",
            entity_type="user",
            details=f"Failed login attempt for username '{uname}'",
            username=uname,
            severity="warning",
            request=request,
        )
        _notify_failed_login(db, uname)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated. Contact administrator.")

    clear_login_throttles(rate_keys)
    if needs_rehash(user.password_hash):
        # Upgrade an older, cheaper hash now that we hold the correct password.
        user.password_hash = hash_password(payload.password)
    user.last_login = clock.now()
    log_audit(
        db,
        action="LOGIN_SUCCESS",
        entity_type="user",
        entity_id=str(user.id),
        details=f"User {user.username} ({user.role}) logged in.",
        user=user,
        request=request,
    )
    sess = None
    with WRITE_LOCK:  # check-then-insert of the work session must be committed before the next login looks
        if shared_mode_on(db):
            sess = login_session(db, user, device_id_of(request), request=request)
        db.commit()

    token = create_access_token(user, sess.id if sess else None)
    return {
        "access_token": token,
        "token_type": "bearer",
        "session": ({"id": sess.id, "started_at": sess.started_at.isoformat(), "device_id": sess.device_id} if sess else None),
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name_en": user.full_name_en,
            "full_name_ar": user.full_name_ar,
            "role": user.role,
            "branch_id": user.branch_id,
            "branch_name_en": user.branch.name_en if user.branch else "",
            "branch_name_ar": user.branch.name_ar if user.branch else "",
            "email": user.email,
            "permissions": permissions_for(user, get_settings_dict(db)),
        },
    }


@router.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Any signed-in user changes his own password. Needs the current one."""
    key = f"pwchange:{current_user.id}"
    check_login_rate_limit(key)
    if not _verify_password(payload.current_password, current_user.password_hash):
        record_failed_login(key)
        log_audit(
            db,
            "PASSWORD_CHANGE_FAILED",
            "user",
            str(current_user.id),
            "Wrong current password.",
            user=current_user,
            severity="warning",
            request=request,
        )
        db.commit()
        raise HTTPException(status_code=400, detail="Current password is wrong.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="The new password must be different.")
    clear_failed_logins(key)
    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = int(current_user.token_version or 0) + 1  # end every earlier session
    log_audit(db, "PASSWORD_CHANGED", "user", str(current_user.id), f"{current_user.username} changed his password.", user=current_user, request=request)
    db.commit()
    return {"status": "changed"}


@router.get("/api/auth/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "full_name_en": current_user.full_name_en,
        "full_name_ar": current_user.full_name_ar,
        "role": current_user.role,
        "branch_id": current_user.branch_id,
        "branch_name_en": current_user.branch.name_en if current_user.branch else "",
        "branch_name_ar": current_user.branch.name_ar if current_user.branch else "",
        "email": current_user.email,
        "permissions": permissions_for(current_user, get_settings_dict(db)),
    }
