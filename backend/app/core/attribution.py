"""Shared-device attribution.

Every authenticated request carries a JWT. When the token has a session id (`sid`, set by the work
session login), every row this request creates in a business table (sale, expense, supplier payment,
stock movement, shift open/close, audit entry) is stamped with that session id, so "who did this
and under which login" is always answerable. Nothing in the business routers has to remember to do it.

Second job: a screen that shows person A but sends person B's token (a stale tab after a quick
switch) must not be able to write. The frontend sends `X-Active-User-Id`; a write whose header
disagrees with the token is refused with 409 `active_user_mismatch` and audited.
"""
from contextvars import ContextVar
from typing import Optional

import jwt
from sqlalchemy import event

from app.core.errors import error_body
from app.models import AuditLog, Expense, Sale, StockMovement, SupplierPayment

_session_id: ContextVar[Optional[int]] = ContextVar("pharmacore_session_id", default=None)

# Auth endpoints decide who the user is, so the screen/token check does not apply to them.
_EXEMPT_PREFIXES = ("/api/auth/", "/api/sessions/unlock")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def current_session_id() -> Optional[int]:
    return _session_id.get()


def _claims(headers) -> dict:
    auth = headers.get(b"authorization", b"").decode("latin-1")
    if not auth.lower().startswith("bearer "):
        return {}
    from app.core.security import ALGORITHM, SECRET_KEY
    try:
        return jwt.decode(auth[7:].strip(), SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        return {}


def _int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _audit_mismatch(claims: dict, header_user: int, path: str, method: str) -> None:
    from app.core.database import SessionLocal
    from app.models import User
    from app.core.security import log_audit
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == _int(claims.get("sub"))).first()
        _session_id_token = _session_id.set(_int(claims.get("sid")))
        try:
            log_audit(db, "SESSION_USER_MISMATCH", "user", str(user.id) if user else "",
                      f"Write {method} {path} refused: screen showed user {header_user}, token belongs to {claims.get('sub')}.",
                      user=user, severity="warning")
            db.commit()
        finally:
            _session_id.reset(_session_id_token)
    finally:
        db.close()


class SessionAttributionMiddleware:
    """Pure ASGI so the context variable reaches endpoints that run in the thread pool."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        claims = _claims(headers)
        sid = _int(claims.get("sid"))
        path, method = scope.get("path", ""), scope.get("method", "GET")
        shown = _int(headers.get(b"x-active-user-id", b"").decode("latin-1"))
        if (claims and shown is not None and method not in _SAFE_METHODS
                and not path.startswith(_EXEMPT_PREFIXES) and shown != _int(claims.get("sub"))):
            from starlette.concurrency import run_in_threadpool
            from starlette.responses import JSONResponse
            await run_in_threadpool(_audit_mismatch, claims, shown, path, method)
            return await JSONResponse(error_body(409, "active_user_mismatch"), status_code=409)(scope, receive, send)
        tok = _session_id.set(sid)
        try:
            await self.app(scope, receive, send)
        finally:
            _session_id.reset(tok)


def _stamp(attr: str):
    def hook(mapper, connection, target):
        if getattr(target, attr, None) is None:
            setattr(target, attr, _session_id.get())
    return hook


def _stamp_audit(mapper, connection, target):
    """Session lifecycle rows (login, switch, lock...) happen before a token with `sid` exists,
    so they point at the session they are about instead."""
    if target.session_id is None:
        if (target.action or "").startswith("SESSION_") and target.entity_type == "work_session" and str(target.entity_id or "").isdigit():
            target.session_id = int(target.entity_id)
        else:
            target.session_id = _session_id.get()


event.listen(AuditLog, "before_insert", _stamp_audit)
for _model in (Sale, Expense, SupplierPayment, StockMovement):
    event.listen(_model, "before_insert", _stamp("session_id"))
