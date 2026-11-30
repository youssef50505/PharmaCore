"""Quick user switch for a shared pharmacy computer: PIN storage and switching without leaving the app."""
import re

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.modules.auth import session_hooks
from app.core.errors import ApiError
from app.core.database import WRITE_LOCK, get_db
from app.models import Notification, User
from app.core.permissions import OWNER_ROLES, is_owner, permissions_for
from app.core.security import (
    LOGIN_FREE_TRIES,
    failed_login_count,
    check_login_rate_limit,
    clear_failed_logins,
    create_access_token,
    get_current_user,
    get_current_user_even_if_locked,
    hash_password,
    log_audit,
    normalize_pin,
    pin_matches,
    record_failed_login,
    verify_password,
)
from app.shared.services import get_settings_dict
from app.core import clock

router = APIRouter()

PIN_RE = re.compile(r"[0-9]{4,8}")


class PinSet(BaseModel):
    current_password: str = Field(max_length=128)
    pin: str


class SwitchRequest(BaseModel):
    user_id: int
    pin: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=128)


def _weak_pin(pin: str) -> bool:
    if len(set(pin)) == 1:
        return True
    digits = [int(c) for c in pin]
    steps = {digits[i + 1] - digits[i] for i in range(len(digits) - 1)}
    return steps in ({1}, {-1})  # 1234, 4321


# Anyone who can close the drawer, see expected cash or manage staff is never switchable by a plain tap.
SENSITIVE_CAPS = ("manage_drawer", "see_expected_cash", "manage_staff")


def _pin_required(db: Session) -> bool:
    return str(get_settings_dict(db).get("session_pin_required", "false")).lower() in ("true", "1", "yes", "on")


def _needs_credential(db: Session, target: User) -> bool:
    """session_pin_required=true: always. false: a tap is enough only for staff with no PIN set who
    are not the owner or a shift manager (they handle the drawer). Anyone with a PIN must type it."""
    if _pin_required(db) or bool(target.pin_hash) or is_owner(target):
        return True
    perms = permissions_for(target, get_settings_dict(db))
    return any(perms.get(c) for c in SENSITIVE_CAPS)


def _user_payload(db: Session, user: User) -> dict:
    return {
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
    }


@router.put("/api/auth/pin")
def set_pin(payload: PinSet, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Set or change my own PIN. Needs the account password."""
    key = f"pinset:{current_user.id}"
    check_login_rate_limit(key)
    if not verify_password(payload.current_password, current_user.password_hash):
        record_failed_login(key)
        log_audit(db, "PIN_CHANGE_FAILED", "user", str(current_user.id), "Wrong password while setting a PIN.", user=current_user, severity="warning", request=request)
        db.commit()
        raise ApiError(400, "current_password_wrong", "Current password is wrong.")
    clear_failed_logins(key)
    pin = normalize_pin(payload.pin)
    if len(payload.pin) > 40 or not PIN_RE.fullmatch(pin) or _weak_pin(pin):
        raise ApiError(400, "pin_invalid", "PIN must be 4 to 8 digits and not obvious (1234, 0000).")
    current_user.pin_hash = hash_password(pin)
    current_user.pin_set_at = clock.now()
    clear_failed_logins(f"pin:{current_user.id}")
    log_audit(db, "PIN_SET", "user", str(current_user.id), f"{current_user.username} set a quick-switch PIN.", user=current_user, request=request)
    db.commit()
    return {"status": "set"}


@router.delete("/api/auth/pin/{user_id}")
def reset_pin(user_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner clears an employee PIN (forgotten or suspected)."""
    if current_user.role != "admin":
        raise ApiError(403, "owner_only", "Only the owner can reset a PIN.")
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise ApiError(404, "user_not_found", "User not found.")
    target.pin_hash = ""
    target.pin_set_at = None
    clear_failed_logins(f"pin:{target.id}")
    log_audit(db, "PIN_RESET", "user", str(target.id), f"Owner cleared the PIN of {target.username}.", user=current_user, severity="warning", request=request)
    db.commit()
    return {"status": "cleared"}


@router.get("/api/auth/switch-roster")
def switch_roster(db: Session = Depends(get_db), current_user: User = Depends(get_current_user_even_if_locked)):
    """People who can be picked on the switch screen: active users of my branch (owner sees all). No secrets."""
    q = db.query(User).filter(User.is_active == True)  # noqa: E712
    if not is_owner(current_user) and current_user.branch_id:
        q = q.filter((User.branch_id == current_user.branch_id) | (User.role.in_(OWNER_ROLES)))
    return [
        {"id": u.id, "full_name_en": u.full_name_en, "full_name_ar": u.full_name_ar, "role": u.role, "has_pin": bool(u.pin_hash), "needs_credential": _needs_credential(db, u), "pin_only": _pin_required(db) and bool(u.pin_hash)}
        for u in q.order_by(User.full_name_en).all()
    ]


@router.post("/api/auth/switch")
def switch_user(payload: SwitchRequest, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user_even_if_locked)):
    """Become another employee on this device with a PIN (or password) without a full logout."""
    ip = request.client.host if request.client else "local"
    key = f"pin:{payload.user_id}"
    ip_key = f"pinip:{ip}"
    check_login_rate_limit(key)
    check_login_rate_limit(ip_key)
    target = db.query(User).filter(User.id == payload.user_id).first()

    def fail(reason: str):
        record_failed_login(key)
        record_failed_login(ip_key)
        log_audit(
            db, "SWITCH_FAILED", "user", str(payload.user_id),
            f"{current_user.username} failed to switch to user #{payload.user_id}: {reason}.",
            user=current_user, severity="warning", request=request,
        )
        if failed_login_count(key) == LOGIN_FREE_TRIES:
            # The throttle just kicked in for this person: tell the owner once per lockout.
            who = target.full_name_en if target else f"#{payload.user_id}"
            who_ar = target.full_name_ar if target else f"#{payload.user_id}"
            db.add(Notification(
                title_en="Repeated wrong PIN on the shared computer",
                title_ar="محاولات PIN غلط متكررة على الجهاز المشترك",
                message_en=f"{LOGIN_FREE_TRIES} wrong PIN/password attempts to switch to {who} (from {current_user.username}). Further attempts are delayed.",
                message_ar=f"{LOGIN_FREE_TRIES} محاولات PIN أو كلمة مرور غلط للتبديل إلى {who_ar} (من حساب {current_user.username}). المحاولات القادمة هتتأخر.",
                category="security",
                severity="warning",
            ))
        db.commit()
        # 403, not 401: a 401 would make the browser drop the CURRENT user's session.
        raise ApiError(403, "pin_or_password_wrong", "Wrong PIN or password.")

    if target and target.id == current_user.id:
        raise ApiError(400, "already_signed_in", "You are already signed in as this user.")
    if not target or not target.is_active:
        return fail("unknown or inactive user")
    if not is_owner(current_user) and not is_owner(target) and target.branch_id != current_user.branch_id:
        # The roster only lists my branch (and the owner); the switch must hold to the same line.
        return fail("user of another branch")
    tap = payload.pin is None and payload.password is None
    if tap and _needs_credential(db, target):
        raise ApiError(400, "pin_or_password_required", "PIN or password required.")
    if payload.password is not None and payload.pin is None and _pin_required(db) and target.pin_hash:
        return fail("password used while a PIN is required")
    if tap:
        ok = True
    elif payload.pin is not None:
        ok = bool(target.pin_hash) and pin_matches(payload.pin, target.pin_hash)
    else:
        ok = verify_password(payload.password or "", target.password_hash)
    if not ok:
        return fail("wrong credential")

    clear_failed_logins(key)
    clear_failed_logins(ip_key)
    # One switch at a time: parallel taps must not each open a session for the same person.
    with WRITE_LOCK:
        db.rollback()  # end the read snapshot so the session lookup sees what a parallel switch just committed
        target.last_login = clock.now()
        log_audit(
            db, "USER_SWITCH", "user", str(target.id),
            f"Switched from {current_user.username} to {target.username} on the same device ({'tap' if tap else 'pin' if payload.pin is not None else 'password'}).",
            user=target, request=request,
        )
        session_hooks.on_switch(db, current_user, target, request)
        # Shared-device mode: sessions._hook_switch (registered in session_hooks) closes the leaving person's
        # session and opens the next one, on the X-Device-Id device, in this transaction. Do not call it twice.
        db.commit()
        from app.modules.auth.sessions import device_id_of, get_active_session
        sess = get_active_session(db, target.id, device_id_of(request))  # opened by the session hook when shared mode is on
    return {
        "access_token": create_access_token(target, sess.id if sess else None),
        "token_type": "bearer",
        "session": ({"id": sess.id, "started_at": sess.started_at.isoformat(), "device_id": sess.device_id} if sess else None),
        "user": _user_payload(db, target),
        "switched_from": {"id": current_user.id, "username": current_user.username},
    }
