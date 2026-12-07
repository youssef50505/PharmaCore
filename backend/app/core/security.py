import hashlib
import hmac
import math
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
import jwt
from fastapi import Depends, Request, status
from app.core.errors import ApiError
from starlette.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import case, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import DATA_DIR, SessionLocal, get_db
from app.models import AuditLog, LoginThrottle, RevokedToken, User
from app.core.permissions import effective_roles, is_owner, permissions_for

def _load_secret_key() -> str:
    """JWT secret: from the environment, else a random key created once and kept next to the database.
    There is no secret written in the source code. On a read-only host (serverless) without the
    environment variable, a random key lives only for this process, so logins end on restart.
    """
    env = os.getenv("PHARMACORE_SECRET_KEY", "").strip()
    if env:
        return env
    key_file = DATA_DIR / ".secret_key"
    try:
        if key_file.exists():
            saved = key_file.read_text().strip()
            if len(saved) >= 32:
                return saved
        new_key = secrets.token_urlsafe(48)
        # Create with 0600 from the start so the key is never readable between write and chmod.
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(new_key)
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
        return new_key
    except OSError:
        return secrets.token_urlsafe(48)


SECRET_KEY = _load_secret_key()
ALGORITHM = "HS256"
# PyJWT only checks exp when the claim is present, so require it (and sub) explicitly.
REQUIRED_CLAIMS = {"require": ["exp", "sub"]}
ACCESS_TOKEN_EXPIRE_HOURS = 12

bearer_scheme = HTTPBearer(auto_error=False)

# Login throttle. Not a lockout: 5 wrong tries are free, then the wait grows 15s, 30s, 60s, 2m, 4m
# and stops at 5 minutes. It ends by itself and a correct login clears it, so the owner is never
# locked out for long. Counted per username and kept in the login_throttle table, so the limit
# holds across processes and restarts (the old in-memory dict let each worker count separately).
LOGIN_FREE_TRIES = 5
LOGIN_BASE_DELAY = 15
LOGIN_MAX_DELAY = 300
LOGIN_FORGET_AFTER = 900


# Account-wide guard (all IPs together) for one username. Much looser and capped at one minute, so
# a guesser spread over many addresses is still slowed, but a few wrong tries from somewhere else
# can never lock the real owner out (they sign in from their own IP with its own counter).
LOGIN_USER_FREE_TRIES = 20
LOGIN_USER_BASE_DELAY = 15
LOGIN_USER_MAX_DELAY = 60


def _delay_for(failures: int, free: int | None = None, base: int | None = None, cap: int | None = None) -> int:
    free = LOGIN_FREE_TRIES if free is None else free
    base = LOGIN_BASE_DELAY if base is None else base
    cap = LOGIN_MAX_DELAY if cap is None else cap
    if failures < free:
        return 0
    return min(base * (2 ** min(failures - free, 20)), cap)


def client_ip_of(request) -> str:
    return request.client.host if request is not None and getattr(request, "client", None) else "local"


def login_keys(username: str, request) -> list[tuple[str, tuple[int, int, int]]]:
    """Throttle keys for a password login: the strict one is per username AND client IP, the
    loose one is per username across all IPs. Each comes with its (free tries, base, cap)."""
    u = username.strip().lower()
    return [
        (f"login:{u}|{client_ip_of(request)}", (LOGIN_FREE_TRIES, LOGIN_BASE_DELAY, LOGIN_MAX_DELAY)),
        (f"loginall:{u}", (LOGIN_USER_FREE_TRIES, LOGIN_USER_BASE_DELAY, LOGIN_USER_MAX_DELAY)),
    ]


def check_login_throttles(keys):
    for key, (free, base, cap) in keys:
        check_login_rate_limit(key, free, base, cap)


def record_failed_logins(keys):
    for key, _ in keys:
        record_failed_login(key)


def clear_login_throttles(keys):
    for key, _ in keys:
        clear_failed_logins(key)


def check_login_rate_limit(key: str, free: int | None = None, base: int | None = None, cap: int | None = None):
    now = time.time()
    with SessionLocal() as db:
        row = db.get(LoginThrottle, key)
        if not row:
            return
        if now - row.last_failure > LOGIN_FORGET_AFTER:
            db.delete(row)
            db.commit()
            return
        delay = _delay_for(row.failures, free, base, cap)
        wait = delay - max(0.0, now - row.last_failure)
        if wait > 0:
            secs = max(1, math.ceil(wait))
            raise ApiError(
                429, "login_throttled",
                f"Too many failed attempts. Try again in {secs} seconds.",
                headers={"Retry-After": str(secs)},
            )


_last_purge = 0.0
LOGIN_PURGE_EVERY = 60


def purge_stale_throttle_rows(now: float | None = None, force: bool = False) -> int:
    """Delete throttle rows nobody will read again. Without this, spraying random usernames
    adds one row per name that is never removed (a row is only dropped when the same key is
    checked again). Runs at most once a minute per process. Returns the rows removed."""
    global _last_purge
    now = time.time() if now is None else now
    if not force and now - _last_purge < LOGIN_PURGE_EVERY:
        return 0
    _last_purge = now
    with SessionLocal() as db:
        n = db.query(LoginThrottle).filter(LoginThrottle.last_failure < now - LOGIN_FORGET_AFTER).delete(synchronize_session=False)
        db.commit()
        return n


def record_failed_login(key: str):
    """Count one failed attempt. The increment is a single UPDATE, so two PostgreSQL workers
    can never both read N and write N+1 (issue #183)."""
    now = time.time()
    purge_stale_throttle_rows(now)
    with SessionLocal() as db:
        stmt = (
            update(LoginThrottle)
            .where(LoginThrottle.key == key)
            .values(
                failures=case(
                    (LoginThrottle.last_failure < now - LOGIN_FORGET_AFTER, 1),
                    else_=LoginThrottle.failures + 1,
                ),
                last_failure=now,
            )
        )
        if db.execute(stmt).rowcount == 0:
            db.add(LoginThrottle(key=key, failures=1, last_failure=now))
        try:
            db.commit()
        except IntegrityError:
            # A concurrent first failure created the row between our UPDATE and INSERT;
            # count ours on top of it, still atomically.
            db.rollback()
            db.execute(stmt)
            db.commit()


def failed_login_count(key: str) -> int:
    """Current consecutive-failure count for a throttle key (0 when forgotten or unknown)."""
    with SessionLocal() as db:
        row = db.get(LoginThrottle, key)
        if row is None or time.time() - row.last_failure > LOGIN_FORGET_AFTER:
            return 0
        return row.failures


def clear_failed_logins(key: str):
    """Forget a throttle key. For a plain username key ("login:<name>") this also clears its
    per-IP rows ("login:<name>|<ip>") and the account-wide row ("loginall:<name>")."""
    with SessionLocal() as db:
        q = db.query(LoginThrottle).filter(LoginThrottle.key == key)
        if key.startswith("login:") and "|" not in key:
            name = key[len("login:"):]
            esc = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            q = db.query(LoginThrottle).filter(
                (LoginThrottle.key == key)
                | (LoginThrottle.key == f"loginall:{name}")
                | LoginThrottle.key.like(f"login:{esc}|%", escape="\\")
            )
        if q.delete(synchronize_session=False):
            db.commit()


# Hash format: "<scheme>$<salt>$<hex>". The scheme names the iteration count, so old hashes
# (pbkdf2_sha256, 120k) keep verifying and are upgraded to the current scheme on the next login.
LEGACY_SCHEME = "pbkdf2_sha256"
CURRENT_SCHEME = "pbkdf2_sha256_600k"
_ITERATIONS = {LEGACY_SCHEME: 120_000, CURRENT_SCHEME: 600_000}


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), _ITERATIONS[CURRENT_SCHEME])
    return f"{CURRENT_SCHEME}${salt}${dk.hex()}"


def needs_rehash(stored_hash: str) -> bool:
    return not (stored_hash or "").startswith(CURRENT_SCHEME + "$")


# Verified in place of a missing account's hash, so the login attempt for an unknown
# username takes the same time as a wrong password and the two stay indistinguishable.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(16))


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt, hex_digest = stored_hash.split("$", 2)
        iterations = _ITERATIONS.get(scheme)
        if iterations is None:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


_PIN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize_pin(pin: str) -> str:
    """A PIN as typed on an Arabic or Persian keyboard (٠-٩) becomes ASCII digits; spaces around it go."""
    return (pin or "").translate(_PIN_DIGITS).strip()


def pin_matches(pin: str, stored_hash: str) -> bool:
    """Check a typed PIN. The normalized form is what new PINs are stored as; the raw text is tried
    too, so a PIN saved before normalization (typed with Arabic digits) still works."""
    if not stored_hash:
        return False
    norm = normalize_pin(pin)
    return verify_password(norm, stored_hash) or (norm != pin and verify_password(pin, stored_hash))


def create_access_token(user: User, sid: Optional[int] = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "branch_id": user.branch_id,
        "tv": int(getattr(user, "token_version", 0) or 0),
        "iat": now,
        "exp": now + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS),
        "jti": uuid.uuid4().hex,  # lets logout end this one token without touching other devices
    }
    if sid:
        payload["sid"] = int(sid)  # shared-device work session this token belongs to
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def purge_expired_revocations(now: float | None = None) -> int:
    now = time.time() if now is None else now
    with SessionLocal() as db:
        n = db.query(RevokedToken).filter(RevokedToken.expires_at < now).delete(synchronize_session=False)
        db.commit()
        return n


def revoke_token(payload: dict) -> None:
    """Deny this token (by jti) until it would have expired. Tokens issued before jti existed
    have none and simply run to their expiry."""
    jti = payload.get("jti")
    if not jti:
        return
    purge_expired_revocations()
    exp = float(payload.get("exp") or (time.time() + ACCESS_TOKEN_EXPIRE_HOURS * 3600))
    with SessionLocal() as db:
        db.merge(RevokedToken(jti=str(jti)[:64], expires_at=exp))
        db.commit()


def is_token_revoked(payload: dict, db: Optional[Session] = None) -> bool:
    jti = payload.get("jti")
    if not jti:
        return False
    if db is not None:
        return db.get(RevokedToken, str(jti)[:64]) is not None
    with SessionLocal() as own:
        return own.get(RevokedToken, str(jti)[:64]) is not None


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options=REQUIRED_CLAIMS)
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "session_expired", "Session expired. Please sign in again.")
    except jwt.InvalidTokenError:
        raise ApiError(401, "token_invalid", "Invalid authentication token.")


def _user_from_token(
    credentials,
    db: Session,
    enforce_session_state: bool,
    request: Optional[Request] = None,
) -> User:
    if not credentials or not credentials.credentials:
        raise ApiError(401, "authentication_required", "Authentication required.")
    token_str = credentials.credentials
    cached = getattr(getattr(request, "state", None), "_auth_cache", None) if request is not None else None
    if cached is not None and cached[0] == id(db) and cached[1] == token_str:
        _, _, payload, user = cached
        if not user.is_active:
            user = None
    else:
        payload = decode_token(token_str)
        user = None
        if not is_token_revoked(payload, db):
            try:
                user_id = int(payload.get("sub") or 0)
            except (TypeError, ValueError):
                raise ApiError(401, "token_invalid", "Invalid authentication token.")
            user = db.query(User).filter(User.id == user_id, User.is_active == True).first()  # noqa: E712
            if user and request is not None:
                request.state._auth_cache = (id(db), token_str, payload, user)
    if is_token_revoked(payload, db):
        raise ApiError(401, "session_closed", "session_closed")
    if not user:
        raise ApiError(401, "user_inactive", "User account not found or deactivated.")
    # A password change bumps token_version, which ends every session started before it.
    if int(payload.get("tv") or 0) != int(user.token_version or 0):
        raise ApiError(401, "session_expired", "Session expired. Please sign in again.")
    if "sid" in payload and payload["sid"] is not None:
        from app.modules.auth.sessions import assert_session_owner, enforce_session
        raw_sid = payload["sid"]
        if isinstance(raw_sid, (bool, float)):
            raise ApiError(401, "token_invalid", "Invalid authentication token.")
        try:
            sid = int(raw_sid)
        except (TypeError, ValueError, OverflowError):
            raise ApiError(401, "token_invalid", "Invalid authentication token.")
        if sid <= 0:
            raise ApiError(401, "token_invalid", "Invalid authentication token.")
        assert_session_owner(db, sid, user.id)
        if enforce_session_state:
            enforce_session(db, sid, user)
    return user


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    return _user_from_token(credentials, db, True, request=request)


def get_current_user_even_if_locked(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Same checks, but a locked or ended work session does not block it. Only for the lock screen's
    "switch user" (the person at the keyboard proves who they are with their own PIN or password)."""
    return _user_from_token(credentials, db, False, request=request)


_DENIED_SEEN: dict = {}
_DENIED_WINDOW_SEC = 600  # one row per user and endpoint per 10 minutes
_DENIED_HOURLY_CAP = 60   # and never more than this many rows per hour overall
_DENIED_HOUR: list = [0.0, 0]


def reset_denied_limiter() -> None:
    _DENIED_SEEN.clear()
    _DENIED_HOUR[:] = [0.0, 0]


def log_denied(user: User, request: Optional[Request], need: str) -> None:
    """Record a 403 on a role/permission guard as one low-noise audit row. Rate limited so a
    script hammering an endpoint cannot flood the table. Uses its own session (the request is
    about to fail) and never raises."""
    try:
        now = time.monotonic()
        path = request.url.path if request else ""
        key = (user.id, request.method if request else "", path)
        last = _DENIED_SEEN.get(key)
        if last is not None and now - last < _DENIED_WINDOW_SEC:
            return
        if now - _DENIED_HOUR[0] > 3600:
            _DENIED_HOUR[:] = [now, 0]
        if _DENIED_HOUR[1] >= _DENIED_HOURLY_CAP:
            return
        if len(_DENIED_SEEN) > 5000:
            _DENIED_SEEN.clear()
        _DENIED_SEEN[key] = now
        _DENIED_HOUR[1] += 1
        db = SessionLocal()
        try:
            log_audit(db, "ACCESS_DENIED", "endpoint", path[:60],
                      f"{user.username} ({user.role}) was refused {request.method if request else ''} {path}: needs {need}"[:480],
                      user=user, severity="info", request=request)
            db.commit()
        finally:
            db.close()
    except Exception:  # auditing a refusal must never change the refusal
        pass


def require_roles(allowed_roles: Iterable[str]):
    allowed = set(allowed_roles)

    def checker(request: Request, current_user: User = Depends(get_current_user)) -> User:
        if not (effective_roles(current_user) & allowed):
            log_denied(current_user, request, "role " + "/".join(sorted(allowed)))
            raise ApiError(
                403, "role_forbidden",
                f"Permission denied. Required role: {', '.join(sorted(allowed))}",
            )
        return current_user

    return checker


def require_capability(capability: str):
    """Permission-based guard: the role default plus the user's own allow/deny overrides.
    Use this instead of require_roles where the owner can grant the permission per employee."""

    def checker(request: Request, current_user: User = Depends(get_current_user)) -> User:
        if not permissions_for(current_user).get(capability, False):
            log_denied(current_user, request, "permission " + capability)
            raise ApiError(
                403, "permission_required",
                f"Permission denied. Required permission: {capability}",
            )
        return current_user

    return checker


def log_audit(
    db: Session,
    action: str,
    entity_type: str = "",
    entity_id: str = "",
    details: str = "",
    user: Optional[User] = None,
    username: str = "system",
    severity: str = "info",
    request: Optional[Request] = None,
):
    ip = "127.0.0.1"
    if request and request.client:
        ip = request.client.host
    entry = AuditLog(
        user_id=user.id if user else None,
        branch_id=getattr(user, "branch_id", None) if user else None,
        username=user.username if user else username,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id else "",
        details=details,
        ip_address=ip,
        severity=severity,
    )
    db.add(entry)


def in_own_branch(user: User, branch_id) -> bool:
    """The owner reaches every branch; anyone else only the branch his account belongs to.
    Use it on an object found by id (path parameter), which the router-level branch_scope guard cannot see."""
    return is_owner(user.role) or (user.branch_id is not None and branch_id == user.branch_id)


async def branch_scope(request: Request, db: Session = Depends(get_db)):
    """Router-level guard: a user who is not an admin works in his own branch only.

    - a branch_id in the query string or in the JSON body that is not his own branch gives 403
    - a list request without branch_id is narrowed to his own branch (so "all branches" is admin only)
    Requests without a valid token pass through untouched; the endpoint's own auth answers them.
    """
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return
    token_str = auth[7:].strip()

    def _lookup():
        payload = jwt.decode(token_str, SECRET_KEY, algorithms=[ALGORITHM], options=REQUIRED_CLAIMS)
        user = db.query(User).filter(User.id == int(payload.get("sub", 0)), User.is_active == True).first()  # noqa: E712
        return (payload, user) if user else None

    try:
        found = await run_in_threadpool(_lookup)  # keep the blocking query off the event loop
    except Exception:
        return
    if not found:
        return
    payload, user = found
    request.state._auth_cache = (id(db), token_str, payload, user)
    if is_owner(user.role):
        return
    if not user.branch_id:
        # Owner decision: a non-admin account without a branch is blocked, not
        # silently given access to every branch. He can still read his own session.
        if request.url.path not in ("/api/auth/me", "/api/auth/change-password"):
            raise ApiError(
                403, "branch_unlinked",
                "حسابك غير مرتبط بأي فرع. تواصل مع المالك لربط حسابك بفرع أولاً.",
            )
        return
    own = user.branch_id

    def _bad(value) -> bool:
        try:
            return value is not None and int(value) != own
        except (TypeError, ValueError):
            return True

    from urllib.parse import parse_qsl, urlencode
    pairs = parse_qsl(request.scope.get("query_string", b"").decode(), keep_blank_values=True)
    for k, v in pairs:
        if k.endswith("branch_id") and v != "" and _bad(v):
            raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
    if request.method == "GET" and not any(k == "branch_id" and v != "" for k, v in pairs):
        pairs = [(k, v) for k, v in pairs if k != "branch_id"] + [("branch_id", str(own))]
        request.scope["query_string"] = urlencode(pairs).encode()
        if hasattr(request, "_query_params"):
            del request._query_params
    if request.method in ("POST", "PUT", "PATCH") and "json" in request.headers.get("content-type", ""):
        try:
            import json as _json
            body = _json.loads((await request.body()) or b"null")
        except Exception:
            return
        if isinstance(body, dict):
            for k, v in body.items():
                if k.endswith("branch_id") and _bad(v):
                    raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
