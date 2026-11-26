"""Shared-device work sessions API (lane A). See docs/shared-device-sessions-contract.md."""
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..models import User, WorkSession
from ..permissions import permissions_for
from ..security import (
    check_login_rate_limit, clear_failed_logins, create_access_token, decode_token, get_current_user,
    log_audit, record_failed_login,
)
from ..services import get_settings_dict
from ..sessions import (
    close_session, device_id_of, get_active_session, open_session, session_row, session_settings, shared_mode_on,
    sweep, touch, verify_session_credential,
)

router = APIRouter()
MANAGER_ROLES = ("admin", "shift_manager")


class LockIn(BaseModel):
    last_activity_at: Optional[datetime] = None


class UnlockIn(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    pin: Optional[str] = None


class CloseIn(BaseModel):
    ended_at: datetime
    reason: Optional[str] = None


def _naive(v: datetime) -> datetime:
    from datetime import timezone
    return v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v


def _my_session(db: Session, request: Request, user: User) -> Optional[WorkSession]:
    from ..sessions import session_for_request
    s = session_for_request(request, db)
    if s is not None and s.user_id != user.id:
        return None
    return s


def _login_shape(db: Session, user: User, s: WorkSession) -> dict:
    return {
        "access_token": create_access_token(user, s.id), "token_type": "bearer",
        "session": {"id": s.id, "started_at": s.started_at.isoformat(), "device_id": s.device_id},
        "user": {
            "id": user.id, "username": user.username, "full_name_en": user.full_name_en, "full_name_ar": user.full_name_ar,
            "role": user.role, "branch_id": user.branch_id,
            "branch_name_en": user.branch.name_en if user.branch else "", "branch_name_ar": user.branch.name_ar if user.branch else "",
            "email": user.email, "permissions": permissions_for(user, get_settings_dict(db)),
        },
    }


@router.post("/api/auth/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    """Ends the caller's work session. Accepts a token whose session already ended (second call is a no-op)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required.")
    payload = decode_token(auth[7:].strip())
    sid = payload.get("sid")
    s = db.get(WorkSession, int(sid)) if sid else None
    if s is None or s.user_id != int(payload.get("sub") or 0):
        return {"status": "no_session"}
    if s.status == "closed":
        return {"status": "already_closed", "session": session_row(s)}
    close_session(db, s, "logout", actor=s.user, request=request)
    db.commit()
    return {"status": "closed", "session": session_row(s)}


@router.post("/api/sessions/heartbeat")
def heartbeat(request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _my_session(db, request, current_user)
    if s is not None:
        touch(db, s)
        db.commit()
    cfg = session_settings(db)
    return {"status": s.status if s else "no_session", "idle_lock_minutes": cfg["idle_lock_minutes"], "server_time": datetime.now().isoformat()}


@router.post("/api/sessions/lock")
def lock(payload: LockIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _my_session(db, request, current_user)
    if s is None:
        raise HTTPException(status_code=409, detail="no_session")
    cfg = session_settings(db)
    now = datetime.now()
    counted = now
    if payload.last_activity_at:
        from datetime import timedelta
        counted = min(_naive(payload.last_activity_at) + timedelta(minutes=cfg["idle_grace_minutes"]), now)
    close_session(db, s, "lock", at=now, counted_end=counted, actor=current_user, request=request)
    db.commit()
    return {"status": "locked", "session": session_row(s)}


@router.post("/api/sessions/unlock")
def unlock(payload: UnlockIn, request: Request, db: Session = Depends(get_db)):
    """The same person unlocks with a locked (or closed) session's token + password/PIN and gets a new session."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required.")
    tok = decode_token(auth[7:].strip())
    user = db.query(User).filter(User.id == int(tok.get("sub") or 0), User.is_active == True).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=401, detail="User account not found or deactivated.")
    if payload.username and payload.username.strip().lower() != user.username.lower():
        log_audit(db, "SESSION_UNLOCK_DENIED", "user", str(user.id), f"Unlock attempted as '{payload.username}' on {user.username}'s lock screen.", user=user, severity="warning", request=request)
        db.commit()
        raise HTTPException(status_code=403, detail="Only the person who locked it can unlock it. Use switch user.")
    if int(tok.get("tv") or 0) != int(user.token_version or 0):
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    key = f"login:{user.username.lower()}"
    check_login_rate_limit(key)
    if not verify_session_credential(db, user, payload.password, payload.pin):
        record_failed_login(key)
        log_audit(db, "LOGIN_FAILED", "user", str(user.id), f"Failed unlock for {user.username}.", user=user, severity="warning", request=request)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    clear_failed_logins(key)
    s = open_session(db, user, device_id_of(request), "unlock", request=request)
    db.commit()
    return _login_shape(db, user, s)


@router.get("/api/sessions/current")
def current(request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    on = shared_mode_on(db)
    if on and sweep(db):
        db.commit()
    device = device_id_of(request)
    me = _my_session(db, request, current_user)
    rows = db.query(WorkSession).options(joinedload(WorkSession.user)).filter(WorkSession.status == "open").all() if on else []
    is_boss = current_user.role in MANAGER_ROLES
    visible = []
    for s in rows:
        if is_boss and (current_user.role == "admin" or s.branch_id == current_user.branch_id):
            visible.append(s)
        elif s.user_id == current_user.id or (current_user.role != "delivery" and s.device_id == device and s.branch_id == current_user.branch_id):
            visible.append(s)
    out = []
    for s in visible:
        r = session_row(s)
        if not is_boss and s.user_id != current_user.id:
            r = {k: r[k] for k in ("id", "user_id", "name_ar", "name_en", "role", "status", "started_at", "device_id")}
        r["session_id"] = s.id
        r["minutes_so_far"] = r.get("minutes")
        out.append(r)
    return {"mode": on, "device_id": device, "on_now": out, "me": session_row(me) if me else None}


@router.get("/api/sessions")
def list_sessions(
    user_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if shared_mode_on(db) and sweep(db):
        db.commit()
    q = db.query(WorkSession).options(joinedload(WorkSession.user))
    if current_user.role == "admin":
        pass
    elif current_user.role == "shift_manager" and current_user.branch_id:
        q = q.filter(WorkSession.branch_id == current_user.branch_id)
    else:
        q = q.filter(WorkSession.user_id == current_user.id)
    if user_id:
        q = q.filter(WorkSession.user_id == user_id)
    if date_from:
        q = q.filter(WorkSession.started_at >= datetime.combine(date_from, time.min))
    if date_to:
        q = q.filter(WorkSession.started_at < datetime.combine(date_to + timedelta(days=1), time.min))
    rows = [session_row(s) for s in q.order_by(WorkSession.id.desc()).limit(500).all()]
    return {"sessions": rows, "total_minutes": sum(r["minutes"] for r in rows)}


@router.post("/api/sessions/{session_id}/close")
def close_forgotten(session_id: int, payload: CloseIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Only the owner or a shift manager can fix a session.")
    s = db.query(WorkSession).options(joinedload(WorkSession.user)).filter(WorkSession.id == session_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Session not found.")
    if current_user.role != "admin" and s.branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="You can only fix sessions in your own branch.")
    end = _naive(payload.ended_at)
    if end < s.started_at:
        raise HTTPException(status_code=400, detail="End time is before the session started.")
    if end > datetime.now() + timedelta(minutes=1):
        raise HTTPException(status_code=400, detail="End time is in the future.")
    old = s.counted_end.isoformat(timespec="seconds") if s.counted_end else "open"
    s.ended_at = s.counted_end = end
    s.status = "closed"
    s.end_reason = (payload.reason or "forced")[:20]
    s.needs_review = False
    from ..sessions import sync_attendance, _audit
    _audit(db, "SESSION_CORRECTED", s, current_user, f"{s.user.username if s.user else s.user_id}: {old} -> {end.isoformat(timespec='seconds')}", severity="warning", request=request)
    sync_attendance(db, s)
    db.commit()
    return session_row(s)
