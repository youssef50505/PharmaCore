"""Idempotency-Key for money-moving POSTs (supplier payments, supplier returns, purchase orders, advances, expenses, cash-outs, insurance settlements).

Stripe-style semantics, header optional so older clients keep working:
  * no header                      -> the request runs as before
  * new key                        -> runs once; a 2xx answer is stored for 24 hours
  * same key, same body, same path -> the stored answer is replayed (header `Idempotent-Replayed: true`),
                                      nothing runs a second time
  * same key, different body/path  -> 422 `idempotency_key_reused`
  * same key while the first is still running -> 409 `idempotency_request_in_progress`
Failed requests (4xx/5xx) are not stored, so the client can fix the input and retry with the same key.
Keys are scoped to the signed-in user. Sales keep their own older idempotency_key field.
"""
import hashlib
import re
from datetime import timedelta

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.attribution import _claims, _int
from app.core.errors import error_body

TTL = timedelta(hours=24)
STALE_RUNNING = timedelta(minutes=5)
MAX_BODY = 1_000_000

PATHS = re.compile(
    r"^/api/(suppliers/payments|suppliers/\d+/returns|purchases|purchases/\d+/receive|advances|advances/settle|finance/expenses|shifts/\d+/cash-out|insurance/companies/\d+/settlements)$"
)


def _begin(user_id: int, key: str, path: str, body_hash: str):
    """Returns ('new', id) | ('replay', row) | ('mismatch', None) | ('busy', None)."""
    from app.core.database import SessionLocal, WRITE_LOCK
    from app.models import IdempotencyKey
    now = clock.now()
    with WRITE_LOCK:
        db = SessionLocal()
        try:
            db.query(IdempotencyKey).filter(IdempotencyKey.expires_at < now).delete(synchronize_session=False)
            row = db.query(IdempotencyKey).filter(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key).first()
            if row and row.status_code is None and row.created_at and now - row.created_at > STALE_RUNNING:
                db.delete(row)  # the first request died without answering: let this one run
                db.flush()
                row = None
            if row:
                db.commit()
                if row.path != path or row.body_hash != body_hash:
                    return "mismatch", None
                if row.status_code is None:
                    return "busy", None
                return "replay", (row.status_code, row.response_body or "", row.content_type or "application/json")
            row = IdempotencyKey(user_id=user_id, key=key, path=path, body_hash=body_hash, expires_at=now + TTL)
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return "busy", None
            return "new", row.id
        finally:
            db.close()


def _token_still_valid(headers) -> bool:
    """The middleware runs before auth, so a replay must not answer a revoked, expired or locked session or a
    deactivated user with the stored 2xx: such a request goes on to the endpoint, which answers 401."""
    from fastapi.security import HTTPAuthorizationCredentials
    from app.core.database import SessionLocal
    from app.core.errors import ApiError
    from app.core.security import _user_from_token
    auth = headers.get(b"authorization", b"").decode("latin-1")
    db = SessionLocal()
    try:
        _user_from_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip()), db, True)
        return True
    except ApiError:
        return False
    finally:
        db.close()


def _finish(row_id: int, status: int, body: str, content_type: str) -> None:
    from app.core.database import SessionLocal, WRITE_LOCK
    from app.models import IdempotencyKey
    with WRITE_LOCK:
        db = SessionLocal()
        try:
            row = db.get(IdempotencyKey, row_id)
            if row is not None:
                if 200 <= status < 300:
                    row.status_code, row.response_body, row.content_type = status, body, content_type[:80]
                else:
                    db.delete(row)  # not stored: the client may fix the input and retry with the same key
                db.commit()
        finally:
            db.close()


class IdempotencyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or not PATHS.match(scope.get("path", "")):
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        raw_key = headers.get(b"idempotency-key")
        user_id = _int(_claims(headers).get("sub"))
        if raw_key is None or user_id is None:
            return await self.app(scope, receive, send)  # header is optional; no valid token: the endpoint answers 401
        key = raw_key.decode("latin-1").strip()
        if not 1 <= len(key) <= 120:
            return await JSONResponse(error_body(422, "idempotency_key_invalid"), status_code=422)(scope, receive, send)

        chunks, more = [], True
        while more:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        body = b"".join(chunks)
        if len(body) > MAX_BODY:
            return await self.app(scope, _replay_receive(body), send)  # too large to hash cheaply: run as before
        if not await run_in_threadpool(_token_still_valid, headers):
            return await self.app(scope, _replay_receive(body), send)  # no stored answer for a dead session
        path = scope["path"]
        state, info = await run_in_threadpool(_begin, user_id, key, path, hashlib.sha256(body).hexdigest())

        if state == "mismatch":
            return await JSONResponse(error_body(422, "idempotency_key_reused"), status_code=422)(scope, receive, send)
        if state == "busy":
            return await JSONResponse(error_body(409, "idempotency_request_in_progress"), status_code=409)(scope, receive, send)
        if state == "replay":
            status, text, ctype = info
            resp = Response(text, status_code=status, media_type=ctype, headers={"Idempotent-Replayed": "true"})
            return await resp(scope, receive, send)

        status_holder, ctype_holder, out = [500], ["application/json"], []

        async def capture(message):
            if message["type"] == "http.response.start":
                status_holder[0] = message["status"]
                for k, v in message.get("headers", []):
                    if k.lower() == b"content-type":
                        ctype_holder[0] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                out.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, _replay_receive(body), capture)
        except BaseException:
            await run_in_threadpool(_finish, info, 500, "", "")
            raise
        text = b"".join(out).decode("utf-8", "replace")
        await run_in_threadpool(_finish, info, status_holder[0], text, ctype_holder[0])


def _replay_receive(body: bytes):
    sent = [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return receive
