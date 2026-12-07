"""Idempotency-Key for every POST that moves money, stock or the document behind it.

Stripe-style semantics, header optional so older clients keep working:
  * no header                      -> the request runs as before, under a derived key that only guards against two
                                      simultaneous submits of the same body: a second request while the first is still
                                      running gets 409, and nothing is ever replayed or called "unknown" for it. A
                                      legitimate repeat a minute later (same cart, another customer) must still go
                                      through, so a derived key has no memory beyond the request it guards.
  * new key                        -> runs once; a 2xx answer is stored for 24 hours
  * same key, same body, same path -> the stored answer is replayed (header `Idempotent-Replayed: true`),
                                      nothing runs a second time
  * same key, different body/path  -> 422 `idempotency_key_reused`
  * same key while the first is still running -> 409 `idempotency_request_in_progress`
  * same key, first request died without answering (older than STALE_RUNNING) -> 499 `idempotency_outcome_unknown`.
                                      It is NOT re-run: the write may already have committed, and running it again
                                      would duplicate a shipment or a payment. The row is kept as a tombstone.
Rejected requests (4xx) are not stored, so the client can fix the input and retry with the same key. A 5xx keeps the
key as an unknown outcome for the same reason a dead request does: the side effect may have landed before the error.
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
# A request that stopped without answering, and was never finished, is answered with this instead of being re-run. 499
# is not a status a client should treat as success or as a clean refusal: it says "we do not know whether this ran".
OUTCOME_UNKNOWN = 499
OUTCOME_UNKNOWN_DETAIL = ("The earlier attempt with this Idempotency-Key has not answered yet, and it may already have "
                          "been saved. Check the document before you send it again.")
OUTCOME_UNKNOWN_DETAIL_AR = ("المحاولة السابقة بالمفتاح ده لسه مش معروف إذا اتنفذت ولا لأ، وممكن تكون اتسجلت. "
                             "راجع المستند قبل ما تبعت تاني.")
# The three answers a key can get, each saying a different thing: wait for the running request, check before
# resending a dead one, or stop - this key already belongs to another request.
IN_PROGRESS_DETAIL_AR = "الطلب ده لسه شغّال. استنى شوية وبعدين جرّب تاني، ومتبعتوش مرتين."
KEY_REUSED_DETAIL_AR = ("المفتاح ده استخدم قبل كده لطلب تاني. اعمل تحديث للصفحة وجرّب من جديد بمفتاح جديد.")
STALE_RUNNING = timedelta(minutes=5)
MAX_BODY = 1_000_000

# One entry per POST that creates money, moves stock, or creates/decides the document those are read from. The list is
# read by tests/test_idempotency_money_paths.py, so a money route added without a line here fails there.
#
# What is deliberately absent: edits of an existing document (PUT/PATCH) and deletes are idempotent by nature - sending
# the same edit twice leaves the same row - and the middleware only intercepts POST. Reads and documents that carry no
# figure (a supplier's address, a held invoice) are out: the list stays about money.
MONEY_PATHS = (
    # supplier money
    r"/api/suppliers/payments",
    r"/api/suppliers/\d+/returns",
    # purchasing: the order, its receipt, and the two decisions on it
    r"/api/purchases",
    r"/api/purchases/\d+/receive",
    r"/api/purchases/\d+/approve",
    r"/api/purchases/\d+/cancel",
    # customer money: a payment was ignored here once, and two payments went in (#2314 follow-up)
    r"/api/customers/\d+/payments",
    r"/api/customers/\d+/write-off",
    # sales, refunds and returns
    r"/api/sales",
    r"/api/sales/\d+/refund",
    r"/api/sales/\d+/returns",
    r"/api/sales/\d+/delivery/remit",
    r"/api/returns",
    r"/api/return-approval-requests/\d+/(?:approve|reject)",
    # stock
    r"/api/inventory/adjust",
    r"/api/inventory/stocktake",
    r"/api/inventory/counts/\d+/approve",
    r"/api/branches/transfers",
    r"/api/transfers/ship",
    r"/api/transfers/\d+/receive",
    r"/api/expirations/\d+/action",
    r"/api/medicines/batches",
    # the drawer
    r"/api/shifts/open",
    r"/api/shifts/\d+/close",
    r"/api/shifts/\d+/reopen",
    r"/api/shifts/\d+/corrections",
    r"/api/shifts/\d+/handover",
    r"/api/shifts/\d+/cash-out",
    r"/api/cash-out-requests/\d+/(?:approve|reject)",
    # the books
    r"/api/ledger/opening-balances",
    r"/api/ledger/opening-balances/parties",
    r"/api/ledger/opening-balances/parties/correct",
    r"/api/ledger/statutory-dues/settlements",
    # payroll and advances
    r"/api/advances",
    r"/api/advances/settle",
    r"/api/advances/\d+/(?:cancel|skip)",
    r"/api/payroll/run",
    r"/api/finance/expenses",
    # insurance money
    r"/api/insurance/companies/\d+/settlements",
)
PATHS = re.compile(r"^(?:" + "|".join(MONEY_PATHS) + r")$")


def _auto_key(user_id: int, path: str, body: bytes) -> str:
    """A key derived from the request itself, for a client that sent no header.

    It guards one thing only: two copies of the same submit arriving together. It is not a stored answer and not an
    unknown outcome - a shop that sells the same cart twice, a minute apart, is a real sale, not a duplicate."""
    return "auto:" + hashlib.sha256(f"{user_id}|{path}|".encode("utf-8") + body).hexdigest()[:32]


def _begin(user_id: int, key: str, path: str, body_hash: str, auto: bool = False):
    """Returns ('new', id) | ('replay', row) | ('mismatch', None) | ('busy', None)."""
    from app.core.database import SessionLocal, WRITE_LOCK
    from app.models import IdempotencyKey
    now = clock.now()
    with WRITE_LOCK:
        db = SessionLocal()
        try:
            # expired rows go, and a tombstone (499) carries the same 24h expiry as a stored answer, so a dead key is
            # freed on the same clock instead of living forever
            db.query(IdempotencyKey).filter(IdempotencyKey.expires_at < now).delete(synchronize_session=False)
            row = db.query(IdempotencyKey).filter(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key).first()
            if auto:
                # derived key: the only state it reads is "a copy of this request is running right now". A stored
                # answer is cleared and the request runs, because the same cart sold twice is two sales.
                if row and row.status_code is None and row.created_at and now - row.created_at <= STALE_RUNNING:
                    db.commit()
                    return "busy", None
                if row:
                    db.delete(row)
                    db.flush()
                fresh = IdempotencyKey(user_id=user_id, key=key, path=path, body_hash=body_hash,
                                       expires_at=now + STALE_RUNNING)
                db.add(fresh)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    return "busy", None
                return "new", fresh.id
            if row and row.status_code is None and row.created_at and now - row.created_at > STALE_RUNNING \
                    and (row.path != path or row.body_hash != body_hash):
                db.commit()
                return "mismatch", None  # a different request reusing the key: refused, and the dead row is left as is
            if row and row.status_code is None and row.created_at and now - row.created_at > STALE_RUNNING:
                # The first request died without answering. Its write may already have committed, so this key is not
                # freed: it is turned into a tombstone that says the outcome is unknown. Re-running here is how a
                # shipment or a payment was recorded twice (#2314 follow-up).
                row.status_code = OUTCOME_UNKNOWN
                row.response_body = ""
                row.content_type = "application/json"
                db.commit()
                return "unknown", {"path": row.path, "at": row.created_at.isoformat() if row.created_at else None}
            if row:
                db.commit()
                # the key names one request: a different body is a different request, whatever happened to the first
                if row.path != path or row.body_hash != body_hash:
                    return "mismatch", None
                if row.status_code == OUTCOME_UNKNOWN:
                    return "unknown", {"path": row.path, "at": row.created_at.isoformat() if row.created_at else None}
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


def _finish(row_id: int, status: int, body: str, content_type: str, store: bool = True) -> None:
    from app.core.database import SessionLocal, WRITE_LOCK
    from app.models import IdempotencyKey
    with WRITE_LOCK:
        db = SessionLocal()
        try:
            row = db.get(IdempotencyKey, row_id)
            if row is not None and not store:
                db.delete(row)  # a derived key leaves no memory behind: the next identical request runs
                db.commit()
                return
            if row is not None:
                if 200 <= status < 300:
                    row.status_code, row.response_body, row.content_type = status, body, content_type[:80]
                elif status >= 500:
                    # the write may have committed before the error: the key stays, as an unknown outcome
                    row.status_code, row.response_body, row.content_type = OUTCOME_UNKNOWN, "", "application/json"
                else:
                    db.delete(row)  # 4xx: nothing was written, the client may fix the input and retry with this key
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
        if user_id is None:
            return await self.app(scope, receive, send)  # no valid token: the endpoint answers 401
        auto = raw_key is None
        key = ""
        if not auto:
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
        if auto:
            key = _auto_key(user_id, path, body)
        state, info = await run_in_threadpool(_begin, user_id, key, path, hashlib.sha256(body).hexdigest(), auto)

        if state == "mismatch":
            return await JSONResponse(
                error_body(422, "idempotency_key_reused", detail_ar=KEY_REUSED_DETAIL_AR),
                status_code=422,
            )(scope, receive, send)
        if state == "busy":
            return await JSONResponse(
                error_body(409, "idempotency_request_in_progress", detail_ar=IN_PROGRESS_DETAIL_AR),
                status_code=409,
            )(scope, receive, send)
        if state == "unknown":
            # where to look and when, beside the sentence: the first attempt's path and the minute it started
            return await JSONResponse(
                error_body(OUTCOME_UNKNOWN, OUTCOME_UNKNOWN_DETAIL, "idempotency_outcome_unknown",
                           detail_ar=OUTCOME_UNKNOWN_DETAIL_AR,
                           retry_path=(info or {}).get("path"), retry_at=(info or {}).get("at")),
                status_code=OUTCOME_UNKNOWN,
            )(scope, receive, send)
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
            await run_in_threadpool(_finish, info, 500, "", "", not auto)
            raise
        text = b"".join(out).decode("utf-8", "replace")
        await run_in_threadpool(_finish, info, status_holder[0], text, ctype_holder[0], not auto)


def _replay_receive(body: bytes):
    sent = [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return receive
