"""Optional error reporting to Sentry. Strictly opt-in and built so no patient or sales data can leave the PC.

Off unless PHARMACORE_SENTRY_DSN is set. Without it nothing here imports the Sentry package, opens a connection or
changes any behaviour. With it, only crash reports are sent (no performance traces), and every event is rebuilt from an
allow-list in `scrub_event`: exception type, the code location of each stack frame, severity, version, environment and a
fixed server name. Everything else is dropped: request bodies, headers, cookies, query strings, user and IP, exception
and log messages (they can hold a customer name or a phone number), local variables, breadcrumbs, file paths outside
the app, host name. Tested in tests/test_monitoring.py with a real event pipeline.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger("pharmacore.monitoring")

REDACTED = "[redacted]"
FIXED_SERVER_NAME = "pharmacore"
_DIGITS = re.compile(r"\d+")
_APP_PATH = re.compile(r"(?:^|[\\/])(app[\\/].*)$")
_URL_ORIGIN = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+/(.*)$", re.I)

# A crash reported by the page itself. Bounds are here, not in the route, so every caller gets them.
MAX_CLIENT_FRAMES = 20

_enabled = False


def sentry_dsn() -> str:
    return (os.getenv("PHARMACORE_SENTRY_DSN") or "").strip()


def is_enabled() -> bool:
    return _enabled


def _safe_filename(name: Any) -> str:
    """Keep only the path inside the app package, never the folder of the install or a user name in a path."""
    text = str(name or "").replace("\\", "/")
    m = _APP_PATH.search(text)
    if m:
        return m.group(1)
    # A frame from the page is a URL: drop the origin (host, port, any embedded credentials), keep the file path.
    url = _URL_ORIGIN.match(text)
    if url:
        return url.group(1)[:200]
    return text.rsplit("/", 1)[-1]


def _scrub_frame(frame: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "filename": _safe_filename(frame.get("filename") or frame.get("module")),
        "function": str(frame.get("function") or ""),
        "lineno": frame.get("lineno"),
        "in_app": bool(frame.get("in_app", False)),
    }
    return {k: v for k, v in out.items() if v not in (None, "")}


def _scrub_exception(exc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"type": str(exc.get("type") or "Exception"), "value": REDACTED}
    if exc.get("module"):
        out["module"] = str(exc["module"])
    stack = exc.get("stacktrace") or {}
    frames = [_scrub_frame(f) for f in (stack.get("frames") or []) if isinstance(f, dict)]
    if frames:
        out["stacktrace"] = {"frames": frames}
    mech = exc.get("mechanism")
    if isinstance(mech, dict):
        out["mechanism"] = {"type": str(mech.get("type") or "generic"), "handled": bool(mech.get("handled", False))}
    return out


def scrub_event(event: dict[str, Any], hint: Any = None) -> dict[str, Any] | None:
    """Rebuild the event from an allow-list. Anything not named here is not sent."""
    out: dict[str, Any] = {}
    for key in ("event_id", "timestamp", "platform", "level", "release", "environment", "sdk"):
        if key in event:
            out[key] = event[key]
    out["server_name"] = FIXED_SERVER_NAME
    exc = event.get("exception")
    if isinstance(exc, dict):
        out["exception"] = {"values": [_scrub_exception(v) for v in (exc.get("values") or []) if isinstance(v, dict)]}
    if event.get("logentry") or event.get("message"):
        out["message"] = REDACTED  # a log line can carry a name, a phone number or an amount
    if event.get("transaction"):
        out["transaction"] = _DIGITS.sub("N", str(event["transaction"]))  # route name only, never a record number
    contexts = event.get("contexts") or {}
    safe_ctx: dict[str, Any] = {}
    for name in ("runtime", "os"):
        c = contexts.get(name)
        if isinstance(c, dict):
            safe_ctx[name] = {k: c[k] for k in ("name", "version") if k in c}
    # Which screen the page was on when it broke. A route name, never a record number or a query string.
    page = contexts.get("page")
    if isinstance(page, dict) and page.get("route"):
        safe_ctx["page"] = {"route": _DIGITS.sub("N", str(page["route"]))[:200]}
    if safe_ctx:
        out["contexts"] = safe_ctx
    return out


def _drop_breadcrumb(crumb: Any, hint: Any = None) -> None:
    return None


def init_monitoring(release: str, transport: Any = None, dsn: str | None = None) -> bool:
    """Start error reporting when a DSN is configured. Returns True when it started. Never raises."""
    global _enabled
    value = (dsn if dsn is not None else sentry_dsn()).strip()
    if not value:
        return False
    try:
        import sentry_sdk

        options: dict[str, Any] = dict(
            dsn=value,
            release=release,
            environment=(os.getenv("PHARMACORE_SENTRY_ENVIRONMENT") or "production").strip() or "production",
            server_name=FIXED_SERVER_NAME,
            max_request_body_size="never",
            traces_sample_rate=0.0,
            send_client_reports=False,
            max_breadcrumbs=0,
            before_send=scrub_event,
            before_breadcrumb=_drop_breadcrumb,
            data_collection={
                "user_info": False,
                "cookies": {"mode": "off"},
                "http_headers": {"request": {"mode": "off"}},
                "http_bodies": [],
                "url_query_params": {"mode": "off"},
                "database_query_data": False,
                "queues": False,
                "stack_frame_variables": False,
                "frame_context_lines": 0,
            },
        )
        if transport is not None:
            options["transport"] = transport
        sentry_sdk.init(**options)
    except Exception:
        logger.warning("error reporting could not start; the server runs without it", exc_info=True)
        return False
    _enabled = True
    logger.info("error reporting to Sentry is ON (no patient or sales data is sent; see docs/monitoring-sentry.md)")
    return True


def capture_exception(exc: BaseException) -> None:
    """Report a handled-by-us server error. No-op when reporting is off. Never raises."""
    if not _enabled:
        return
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:
        logger.debug("could not report the error", exc_info=True)


def capture_client_error(exc_type: Any, frames: Any, route: Any = "", level: Any = "error") -> None:
    """Report a crash the page reported about itself (a blank screen, a failed render).

    The page sends only the exception type, the code location of each frame and the route it was on. The event is built
    here and then rebuilt again by `scrub_event` before it leaves, so a message, a name or a record id in the route
    cannot reach the report.
    """
    if not _enabled:
        return
    clean_frames = [f for f in (frames or []) if isinstance(f, dict)][:MAX_CLIENT_FRAMES]
    event: dict[str, Any] = {
        "platform": "javascript",
        "level": level if level in ("error", "warning", "info") else "error",
        # The request route is what Sentry sets as the transaction; the page route goes in a context the scrubber keeps.
        "contexts": {"page": {"route": str(route or "").split("?")[0][:200]}},
        "exception": {
            "values": [
                {
                    "type": str(exc_type or "Error")[:120],
                    "value": REDACTED,
                    "stacktrace": {"frames": clean_frames},
                    "mechanism": {"type": "generic", "handled": True},
                }
            ]
        },
    }
    try:
        import sentry_sdk

        sentry_sdk.capture_event(event)
    except Exception:
        logger.debug("could not report the page error", exc_info=True)
