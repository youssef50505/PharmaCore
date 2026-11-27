"""Request id + one-line access logging.

Every response carries X-Request-ID (an inbound one is honored, otherwise a fresh
id is minted), and every request gets one log line: method, path, status, duration,
rid. Error responses embed the same id as `request_id`, so a screenshot of a toast
or an error body is enough to find the request in the server log.
"""
import logging
import os
from .config_checks import env_float
import time
import uuid
from contextvars import ContextVar

logger = logging.getLogger("pharmacore")

_request_id: ContextVar[str] = ContextVar("request_id", default="")

_SKIP_LOG = ("/api/health",)

# requests slower than this get a WARNING line (same format) instead of INFO; tests override the attr
SLOW_MS = env_float("PHARMACORE_SLOW_MS", 2000, minimum=0)


def current_request_id() -> str:
    return _request_id.get()


class RequestContextMiddleware:
    """Pure ASGI so the context variable reaches endpoints that run in the thread pool."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        rid = (headers.get(b"x-request-id") or b"").decode("latin-1").strip()[:64]
        if not rid:
            rid = uuid.uuid4().hex[:16]
        token = _request_id.set(rid)
        status = [500]
        t0 = time.perf_counter()

        async def send_with_rid(message):
            if message["type"] == "http.response.start":
                status[0] = message["status"]
                hdrs = list(message.get("headers") or [])
                hdrs.append((b"x-request-id", rid.encode("latin-1")))
                message["headers"] = hdrs
            await send(message)

        try:
            await self.app(scope, receive, send_with_rid)
        finally:
            _request_id.reset(token)
            path = scope.get("path", "")
            if path not in _SKIP_LOG:
                ms = (time.perf_counter() - t0) * 1000
                if ms >= SLOW_MS:
                    logger.warning("slow request: %s %s -> %s (%.0fms) rid=%s", scope.get("method", "?"), path, status[0], ms, rid)
                else:
                    logger.info("%s %s -> %s (%.0fms) rid=%s", scope.get("method", "?"), path, status[0], ms, rid)
