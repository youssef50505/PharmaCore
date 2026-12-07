"""Shared-device work sessions (lane A). Sessions are the source of truth for hours when
`shared_device_mode` is on; every counted segment is mirrored as an Attendance row
(source="session") so the attendance report, overtime and payroll export keep working untouched."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.models import Attendance, AuditLog, SystemSetting, User, WorkSession

DEFAULTS = {
    "shared_device_mode": "false",
    "session_idle_lock_minutes": "10",
    "session_idle_grace_minutes": "2",
    "session_max_hours": "14",
}
END_REASONS = {"logout", "switch", "lock", "idle_timeout", "forgotten", "forced", "shift_close"}


def _setting(db: Session, key: str) -> str:
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return row.value if row and row.value not in (None, "") else DEFAULTS[key]


def shared_mode_on(db: Session) -> bool:
    return _setting(db, "shared_device_mode").strip().lower() in ("1", "true", "yes", "on")


def _int(db: Session, key: str) -> int:
    try:
        return max(int(float(_setting(db, key))), 0)
    except ValueError:
        return int(DEFAULTS[key])


def session_settings(db: Session) -> dict:
    return {
        "shared_device_mode": shared_mode_on(db),
        "idle_lock_minutes": _int(db, "session_idle_lock_minutes"),
        "idle_grace_minutes": _int(db, "session_idle_grace_minutes"),
        "max_hours": _int(db, "session_max_hours"),
    }


def _audit(db: Session, action: str, s: WorkSession, user: Optional[User], details: str, severity: str = "info", request=None) -> None:
    ip = request.client.host if request is not None and getattr(request, "client", None) else "127.0.0.1"
    db.add(AuditLog(
        user_id=user.id if user else s.user_id,
        username=user.username if user else (s.user.username if s.user else "system"),
        action=action, entity_type="work_session", entity_id=str(s.id),
        details=f"{details} (session {s.id}, device {s.device_id})", severity=severity, ip_address=ip,
    ))


def get_active_session(db: Session, user_id: int, device_id: Optional[str] = None) -> Optional[WorkSession]:
    q = db.query(WorkSession).filter(WorkSession.user_id == user_id, WorkSession.status == "open")
    if device_id:
        q = q.filter(WorkSession.device_id == device_id)
    return q.order_by(WorkSession.id.desc()).first()


def close_leftover(db: Session, s: WorkSession, now: datetime, actor: Optional[User] = None, request=None,
                   reason: str = "logout") -> WorkSession:
    """Close a session somebody left open (browser closed, power cut, a second device).

    It counts up to the last thing the person did plus the grace the sweeper allows, never up to "now": the next
    sign-in can be hours later, and paying for that gap would put hours on the attendance sheet that nobody worked.
    A gap longer than the idle limit is flagged for the owner, the same way the sweeper flags a forgotten logout.
    """
    cfg = session_settings(db)
    grace = timedelta(minutes=cfg["idle_grace_minutes"])
    idle = timedelta(minutes=cfg["idle_lock_minutes"]) if cfg["idle_lock_minutes"] else None
    stale = idle is not None and (now - s.last_activity_at) > idle
    # A fresh hand-over (someone walks from one register to the other) still counts up to the sign-in;
    # only a gap longer than the idle limit is cut back to the last activity plus the grace.
    counted_end = min(now, s.last_activity_at + grace) if stale else now
    return close_session(db, s, "forgotten" if stale else reason, at=now,
                         counted_end=counted_end, actor=actor, request=request, needs_review=stale)


def open_session(db: Session, user: User, device_id: str = "default", reason: str = "login", request=None, now: Optional[datetime] = None) -> WorkSession:
    """Open a session for the user. Closes the same user's earlier open sessions first — on every device,
    so one person never counts twice at the same time (double check-in on two registers, unlock elsewhere)."""
    now = now or clock.now()
    for prev in db.query(WorkSession).filter(WorkSession.user_id == user.id, WorkSession.status == "open").all():
        close_leftover(db, prev, now, actor=user, request=request)
    branch_id = user.branch_id
    if not branch_id:
        from app.models import Branch
        row = db.query(Branch.id).first()
        if row is None:
            from app.core.errors import ApiError
            raise ApiError(409, "setup_incomplete", "No branch exists yet. Finish the setup first, then sign in.")
        branch_id = row[0]
    s = WorkSession(user_id=user.id, branch_id=branch_id, device_id=device_id or "default", started_at=now,
                    last_activity_at=now, status="open", start_reason=reason)
    db.add(s)
    db.flush()
    action = {"login": "SESSION_OPENED", "switch": "SESSION_SWITCHED", "unlock": "SESSION_UNLOCKED"}.get(reason, "SESSION_OPENED")
    _audit(db, action, s, user, f"{user.username} started working ({reason})", request=request)
    sync_attendance(db, s, now)
    return s


def close_session(db: Session, s: WorkSession, reason: str, at: Optional[datetime] = None, counted_end: Optional[datetime] = None,
                  actor: Optional[User] = None, request=None, needs_review: bool = False) -> WorkSession:
    if s.status == "closed":
        return s
    if s.status == "locked":  # already stopped counting at the lock; just mark it finished
        s.status = "closed"
        db.flush()
        return s
    now = at or clock.now()
    end = counted_end if counted_end is not None else now
    end = max(min(end, now), s.started_at)
    s.ended_at = now
    s.counted_end = end
    s.status = "locked" if reason == "lock" else "closed"
    s.end_reason = reason
    s.needs_review = bool(needs_review)
    db.flush()
    action = {"lock": "SESSION_LOCKED", "idle_timeout": "SESSION_AUTO_CLOSED", "forgotten": "SESSION_AUTO_CLOSED",
              "switch": "SESSION_SWITCHED"}.get(reason, "SESSION_CLOSED")
    sev = "warning" if reason == "forgotten" else "info"
    _audit(db, action, s, actor, f"session ended: {reason}, counted until {end.isoformat(timespec='seconds')}", severity=sev, request=request)
    sync_attendance(db, s, now)
    return s


def login_session(db: Session, user: User, device_id: str = "default", request=None, now: Optional[datetime] = None) -> WorkSession:
    """Session for a fresh password login. Stale sessions are swept first. If the person is already on this
    device (still active) the same session continues, so hours stay one block. Open sessions of the same person on
    other devices are closed, so one person never counts twice at the same time."""
    now = now or clock.now()
    sweep(db, now)
    for other in db.query(WorkSession).filter(WorkSession.user_id == user.id, WorkSession.status == "open", WorkSession.device_id != device_id).all():
        close_leftover(db, other, now, actor=user, request=request)
    cur = get_active_session(db, user.id, device_id)
    if cur:
        cur.last_activity_at = now
        return cur
    return open_session(db, user, device_id, "login", request=request, now=now)


def switch_session(db: Session, from_user: Optional[User], to_user: User, device_id: str = "default", request=None, now: Optional[datetime] = None) -> WorkSession:
    """Close the current person's session and open the next one. One transaction (caller commits)."""
    now = now or clock.now()
    if from_user is not None:
        cur = get_active_session(db, from_user.id, device_id)
        if cur:
            close_session(db, cur, "switch", at=now, actor=from_user, request=request)
        for lk in db.query(WorkSession).filter(WorkSession.user_id == from_user.id, WorkSession.status == "locked", WorkSession.device_id == device_id).all():
            close_session(db, lk, "switch", at=now, actor=from_user, request=request)  # locked: already stopped counting, just finish it
    return open_session(db, to_user, device_id, "switch", request=request, now=now)


def touch(db: Session, s: WorkSession, now: Optional[datetime] = None) -> None:
    if s.status == "open":
        now = now or clock.now()
        s.last_activity_at = now
        # Reports read the Attendance mirror, so keep it in step while the session runs: without
        # this an open session that crosses midnight shows nothing for the new day until checkout.
        from sqlalchemy import func
        mirrored_day = db.query(func.max(Attendance.work_date)).filter(Attendance.session_id == s.id).scalar()
        if mirrored_day is not None and mirrored_day < now.date():
            sync_attendance(db, s, now)


def sweep(db: Session, now: Optional[datetime] = None) -> int:
    """Lazy auto-close: idle sessions and forgotten logouts. Returns how many were closed."""
    now = now or clock.now()
    cfg = session_settings(db)
    if not cfg["shared_device_mode"]:
        return 0
    idle = timedelta(minutes=cfg["idle_lock_minutes"]) if cfg["idle_lock_minutes"] else None
    grace = timedelta(minutes=cfg["idle_grace_minutes"])
    longest = timedelta(hours=cfg["max_hours"]) if cfg["max_hours"] else None
    n = 0
    for s in db.query(WorkSession).filter(WorkSession.status == "open").all():
        quiet = now - s.last_activity_at
        if idle and quiet > idle and longest and now - s.started_at > longest:
            close_session(db, s, "forgotten", at=now, counted_end=s.last_activity_at + grace, needs_review=True)
            n += 1
        elif idle and quiet > idle:
            close_session(db, s, "idle_timeout", at=now, counted_end=s.last_activity_at + grace)
            n += 1
        elif not idle and longest and quiet > longest:
            # Idle lock disabled: without this, a missed check-out would count unlimited hours.
            # Silence longer than max_hours counts as forgotten; active workers are untouched.
            close_session(db, s, "forgotten", at=now, counted_end=s.last_activity_at + grace, needs_review=True)
            n += 1
    return n


def run_sweep_once() -> int:
    """Timer entry point: sweep with its own DB session, so idle and forgotten sessions close
    (and show in on-now and the review list) even when nobody calls the API. Safe to run next
    to the lazy sweep: close_session ignores sessions that are already closed."""
    from app.core.database import SessionLocal, WRITE_LOCK
    db = SessionLocal()
    try:
        with WRITE_LOCK:
            n = sweep(db)
            if n:
                db.commit()
        return n
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _segments(s: WorkSession, now: datetime):
    """Counted (day, start, end|None) pieces of a session, split at midnight."""
    end = s.counted_end if s.status != "open" else None
    last = min(end or now, now)
    cur = s.started_at
    out = []
    while True:
        midnight = datetime.combine(cur.date() + timedelta(days=1), time.min)
        if last < midnight or (end is not None and last == midnight):
            out.append((cur.date(), cur, end))
            break
        out.append((cur.date(), cur, midnight))
        cur = midnight
    return out


def sync_attendance(db: Session, s: WorkSession, now: Optional[datetime] = None) -> None:
    """Rebuild the Attendance rows mirrored from this session (idempotent)."""
    now = now or clock.now()
    db.query(Attendance).filter(Attendance.session_id == s.id).delete(synchronize_session=False)
    for day, a, b in _segments(s, now):
        db.add(Attendance(user_id=s.user_id, branch_id=s.branch_id, work_date=day, check_in=a, check_out=b,
                          shift_name="Session", status="present", notes="", source="session", session_id=s.id))
    db.flush()


def sessions_minutes(db: Session, user_id: int, start: date, end: date, now: Optional[datetime] = None) -> int:
    """Counted minutes of a user between two dates (inclusive), clipped per day."""
    now = now or clock.now()
    total = 0.0
    for s in db.query(WorkSession).filter(WorkSession.user_id == user_id).all():
        for day, a, b in _segments(s, now):
            if start <= day <= end:
                total += max(((b or now) - a).total_seconds(), 0)
    return int(total // 60)


def session_for_request(request, db: Session) -> Optional[WorkSession]:
    """The WorkSession of the bearer token (its `sid` claim), or None when absent/mode off."""
    from app.core.security import decode_token
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    sid = decode_token(auth[7:]).get("sid")
    return db.get(WorkSession, int(sid)) if sid else None


_last_sweep = {"at": None}


def assert_session_owner(db: Session, sid: int, user_id: int) -> WorkSession:
    """Bind a signed token's session claim to the same user encoded in that token."""
    from app.core.errors import ApiError

    session = db.get(WorkSession, sid)
    if session is None or session.status == "closed":
        raise ApiError(401, "session_closed", "session_closed")
    if session.user_id != user_id:
        raise ApiError(401, "session_user_mismatch", "The work session does not belong to this user.")
    return session


def enforce_session(db: Session, sid: int, user: User) -> None:
    """Called from get_current_user for tokens carrying a `sid`. The guard owns the whole check: the session
    must exist, belong to the user the token names, and still be open. A session belonging to somebody else is
    refused exactly like one that does not exist, so the answer says nothing about who owns that id. 401 when
    the session ended or is locked, otherwise records activity (throttled to once per 20 s) and runs the lazy
    sweep (once per 30 s)."""
    from app.core.errors import ApiError
    now = clock.now()
    if _last_sweep["at"] is None or (now - _last_sweep["at"]).total_seconds() >= 30:
        _last_sweep["at"] = now
        if sweep(db, now):
            db.commit()
    s = db.get(WorkSession, sid)
    if s is None or s.status == "closed" or s.user_id != user.id:
        raise ApiError(401, "session_closed", "session_closed")
    if s.status == "locked":
        raise ApiError(401, "session_locked", "session_locked")
    # The shared sweep above is throttled, so check this token's own session every time: a session that sat idle
    # past the limit must be closed at last activity + grace, not revived by this request (that would count the idle gap as work).
    cfg = session_settings(db)
    if cfg["shared_device_mode"] and cfg["idle_lock_minutes"] and now - s.last_activity_at > timedelta(minutes=cfg["idle_lock_minutes"]):
        grace = timedelta(minutes=cfg["idle_grace_minutes"])
        longest = timedelta(hours=cfg["max_hours"]) if cfg["max_hours"] else None
        if longest and now - s.started_at > longest:
            close_session(db, s, "forgotten", at=now, counted_end=s.last_activity_at + grace, needs_review=True)
        else:
            close_session(db, s, "idle_timeout", at=now, counted_end=s.last_activity_at + grace)
        db.commit()
        raise ApiError(401, "session_closed", "session_closed")
    if (now - s.last_activity_at).total_seconds() >= 20:
        s.last_activity_at = now
        db.commit()


def reset_sweep_throttle() -> None:
    _last_sweep["at"] = None


def verify_session_credential(db: Session, user: User, password: Optional[str] = None, pin: Optional[str] = None) -> bool:
    """Password or PIN (lane B stores PIN hashes with the same PBKDF2 as passwords)."""
    from app.core.security import pin_matches, verify_password
    if pin:
        return bool(getattr(user, "pin_hash", None)) and pin_matches(pin, user.pin_hash)
    return bool(password) and verify_password(password, user.password_hash)


def device_id_of(request) -> str:
    return (request.headers.get("x-device-id") or "default").strip()[:80] or "default"


def session_row(s: WorkSession, now: Optional[datetime] = None) -> dict:
    now = now or clock.now()
    end = s.counted_end if s.status != "open" else min(now, now)
    minutes = int(max(((end or now) - s.started_at).total_seconds(), 0) // 60)
    return {
        "id": s.id, "user_id": s.user_id, "branch_id": s.branch_id, "device_id": s.device_id,
        "name_ar": s.user.full_name_ar if s.user else "", "name_en": s.user.full_name_en if s.user else "",
        "role": s.user.role if s.user else "", "status": s.status,
        "started_at": s.started_at.isoformat(), "last_activity_at": s.last_activity_at.isoformat(),
        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "counted_end": s.counted_end.isoformat() if s.counted_end else None,
        "start_reason": s.start_reason, "end_reason": s.end_reason, "needs_review": bool(s.needs_review),
        "minutes": minutes, "hours": round(minutes / 60, 2),
    }


# --- registered with lane B's session_hooks so quick user switch / login keep sessions in step ---
def _hook_switch(db, from_user, to_user, request) -> None:
    if shared_mode_on(db):
        switch_session(db, from_user, to_user, device_id_of(request) if request is not None else "default", request=request)


def _register() -> None:
    from app.modules.auth import session_hooks
    if _hook_switch not in session_hooks._switch:
        session_hooks.register_switch(_hook_switch)


_register()
