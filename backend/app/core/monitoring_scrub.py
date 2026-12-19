"""The allow-list that decides what a crash report may carry. Pure functions, no Sentry import.

`app/core/monitoring.py` sends the reports; this module decides the contents. Every event is rebuilt from scratch
here: exception type, the code location of each stack frame, severity, version, environment and a fixed server name.
Everything else is dropped: request bodies, headers, cookies, query strings, user and IP, exception and log messages
(they can hold a customer name or a phone number), local variables, breadcrumbs, file paths outside the app, host name.
Tested in tests/test_monitoring.py and tests/test_monitoring_scrub_characterization.py.
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "[redacted]"
FIXED_SERVER_NAME = "pharmacore"
_DIGITS = re.compile(r"\d+")
_APP_PATH = re.compile(r"(?:^|[\\/])(app[\\/].*)$")
_URL_ORIGIN = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]+/(.*)$", re.I)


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
