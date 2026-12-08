"""The single API error envelope.

Every error response the backend produces has this JSON shape::

    {"detail": <str | object>, "code": <str>, "request_id": <str>, "errors": [...]  # errors: 422 only}

* `detail`  human-readable text (English by default, Arabic on request, see app/core/i18n.py). The frontend
            shows it as-is. Existing clients also pattern-match machine strings placed here
            (`session_locked`, `payroll_month_locked`, ...), so those stay byte-identical.
* `code`    stable machine-readable identifier. Clients branch on this, never on `detail` wording.
            Explicit codes come from `ApiError(status, code, detail)`; a legacy `HTTPException` whose detail is
            already a machine token (`session_locked`) uses that token; everything else gets the status default
            from `app/core/error_codes.py`.
* `request_id` the X-Request-ID of the failed request, for support lookups in the server log.
* `errors`  per-field list on 422 validation failures.

All producers (route exceptions, validation, DB conflicts, middleware early answers, the catch-all 500) build
the body through `error_body`, so the shape cannot drift.
"""
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.error_codes import code_for
from app.core.i18n import localize_detail, translate_status_default, wants_arabic
from app.core.requestctx import current_request_id


class ApiError(HTTPException):
    """HTTPException with a stable machine code. Subclasses FastAPI's HTTPException, so every existing
    `except HTTPException` and the default handler path keep working; only the envelope gains `code`."""

    def __init__(self, status_code: int, code: str, detail=None, headers: dict | None = None,
                 detail_ar: str | None = None, extra: dict | None = None):
        super().__init__(status_code=status_code, detail=detail if detail is not None else code, headers=headers)
        self.code = code
        # a caller-built Arabic sentence, for a detail that carries a name or a number the dictionary cannot
        # translate (the record a busy money writer is told about). Preferred over the translation when set.
        self.detail_ar = detail_ar
        # structured facts the screen needs as numbers, not as a sentence it has to parse: the two prices, the
        # percentage a move is, the limit it broke. They ride in the same envelope as top-level fields.
        self.extra = dict(extra or {})


# The envelope's own keys. An error may carry facts beside them, never over them.
_RESERVED_BODY_KEYS = frozenset({"detail", "code", "request_id", "errors"})


def error_body(status_code: int, detail, code: str | None = None, request: Request | None = None, **extra) -> dict:
    """Build the one error envelope. `request` (when given) localizes a string detail."""
    if request is not None:
        detail = localize_detail(detail, request)
    body = {"detail": detail, "code": code or code_for(status_code, detail), "request_id": current_request_id()}
    body.update(extra)
    return body

_MESSAGES = {
    "missing": "هذا الحقل مطلوب",
    "string_too_short": "القيمة قصيرة جدًا",
    "string_too_long": "القيمة طويلة جدًا",
    "string_type": "يجب أن تكون القيمة نصًا",
    "int_parsing": "يجب أن تكون القيمة رقمًا صحيحًا",
    "int_type": "يجب أن تكون القيمة رقمًا صحيحًا",
    "float_parsing": "يجب أن تكون القيمة رقمًا",
    "float_type": "يجب أن تكون القيمة رقمًا",
    "decimal_parsing": "يجب أن تكون القيمة رقمًا",
    "bool_parsing": "القيمة يجب أن تكون نعم أو لا",
    "greater_than": "القيمة أقل من الحد المسموح",
    "greater_than_equal": "القيمة أقل من الحد المسموح",
    "less_than": "القيمة أكبر من الحد المسموح",
    "less_than_equal": "القيمة أكبر من الحد المسموح",
    "string_pattern_mismatch": "الصيغة غير صحيحة (أحرف غير مسموحة)",
    "finite_number": "يجب أن تكون القيمة رقمًا محدودًا",
    "date_parsing": "صيغة التاريخ غير صحيحة",
    "date_from_datetime_parsing": "صيغة التاريخ غير صحيحة",
    "datetime_parsing": "صيغة التاريخ والوقت غير صحيحة",
    "json_invalid": "البيانات المرسلة ليست JSON صالحًا",
    "value_error": "قيمة غير صالحة",
    "literal_error": "قيمة غير مسموح بها",
    "enum": "قيمة غير مسموح بها",
}
_DEFAULT = "قيمة غير صالحة"

# The same per-field reasons in English, for the caller that did not ask for Arabic. The validation handler used
# to build its sentence in Arabic only: it called error_body(422, ...) without the request, so a screen set to
# English got Arabic text on its one most common error (measured: a 422 with Accept-Language: en answered
# "بيانات غير صالحة: ..." while every other error on the same screen was English).
_MESSAGES_EN = {
    "missing": "This field is required",
    "string_too_short": "Value is too short",
    "string_too_long": "Value is too long",
    "string_type": "Value must be text",
    "int_parsing": "Value must be a whole number",
    "int_type": "Value must be a whole number",
    "float_parsing": "Value must be a number",
    "float_type": "Value must be a number",
    "decimal_parsing": "Value must be a number",
    "bool_parsing": "Value must be yes or no",
    "greater_than": "Value is below the allowed minimum",
    "greater_than_equal": "Value is below the allowed minimum",
    "less_than": "Value is above the allowed maximum",
    "less_than_equal": "Value is above the allowed maximum",
    "string_pattern_mismatch": "Format is not valid (characters not allowed)",
    "finite_number": "Value must be a finite number",
    "date_parsing": "Date format is not valid",
    "date_from_datetime_parsing": "Date format is not valid",
    "datetime_parsing": "Date and time format is not valid",
    "json_invalid": "The body is not valid JSON",
    "value_error": "Invalid value",
    "literal_error": "Value not allowed",
    "enum": "Value not allowed",
}
_DEFAULT_EN = "Invalid value"


def _field(loc) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header", "cookie")]
    return ".".join(parts)


def format_validation_errors(errors, arabic: bool = True) -> dict:
    """The 422 body, in the language the caller asked for. `arabic` defaults to True for callers that already know
    they are writing Arabic; the handler passes what the request asked for."""
    messages, default, prefix = ((_MESSAGES, _DEFAULT, "بيانات غير صالحة") if arabic
                                 else (_MESSAGES_EN, _DEFAULT_EN, "Invalid request data"))
    items = []
    for e in errors:
        items.append({"field": _field(e.get("loc", ())), "type": e.get("type", ""), "message": messages.get(e.get("type", ""), default)})
    first = items[0] if items else None
    if first is None:
        detail = prefix
    elif first["field"]:
        detail = f"{prefix}: {first['field']}: {first['message']}"
    else:
        detail = f"{prefix}: {first['message']}"
    return {"detail": detail, "errors": items}


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    formatted = format_validation_errors(exc.errors(), arabic=wants_arabic(request))
    content = error_body(422, formatted["detail"], "validation_error", errors=formatted["errors"])
    return JSONResponse(status_code=422, content=content)


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Same JSON shape as the default handler, plus the request id for support lookups.
    Error details are translated to Arabic when the caller asked for it (see app/i18n.py);
    the English default, status codes and machine-code details are unchanged."""
    detail = exc.detail
    if wants_arabic(request):
        # the framework's own phrase (a wrong link, a body over the limit) has no router and no catalog line: the
        # status carries the Arabic, so a Python upgrade cannot untranslate it
        detail = translate_status_default(exc.status_code, detail)
    detail_ar = getattr(exc, "detail_ar", None)
    if detail_ar and wants_arabic(request):
        detail = detail_ar  # built by the raiser, because it names something the dictionary cannot translate
    extra = {k: v for k, v in (getattr(exc, "extra", None) or {}).items() if k not in _RESERVED_BODY_KEYS}
    if detail_ar:
        # the sentence is in the payload whichever language was asked for, so a screen that shows its own Arabic
        # text beside the numbers does not depend on the request's Accept-Language
        extra["detail_ar"] = detail_ar
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(exc.status_code, detail, getattr(exc, "code", None), request, **extra),
        headers=getattr(exc, "headers", None),
    )


async def integrity_exception_handler(request: Request, exc: IntegrityError):
    """A unique or foreign-key violation that slipped past a check-then-insert (two requests racing, a double
    click, a retry). The database constraint is the real guard; the client gets a clean 409 instead of a 500,
    and the SQL text stays in the server log only."""
    logging.getLogger("pharmacore").warning("integrity conflict on %s %s: %s", request.method, request.url.path,
                                            str(getattr(exc, "orig", exc))[:300])
    detail = "Another request changed this at the same time (duplicate or already used). Refresh and try again."
    return JSONResponse(status_code=409, content=error_body(409, detail, "conflict_concurrent_change", request))


async def out_of_range_exception_handler(request: Request, exc: Exception):
    """A number too big for the database column (an id, offset or limit like 99999999999999999999) used to surface as a
    500. It is a bad request, not a server fault: the client gets a clean 400 and the driver text stays in the log."""
    logging.getLogger("pharmacore").warning("value out of range on %s %s: %s", request.method, request.url.path,
                                            str(getattr(exc, "orig", exc))[:200])
    return JSONResponse(status_code=400, content=error_body(400, "A number in the request is out of range.", "value_out_of_range", request))


# Documented on every owner-router include in main.py (FastAPI additional-responses docs). Every
# endpoint behind those routers requires a bearer token (401) and most are role/capability gated
# (403); the JSON error body is always {"detail", "code", "request_id"} (+ "errors" on 422).
_ERROR_BODY = {
    "application/json": {
        "schema": {
            "type": "object",
            "properties": {
                "detail": {"type": "string"},
                "code": {"type": "string", "description": "Stable machine-readable error code."},
                "request_id": {"type": "string"},
            },
            "required": ["detail", "code", "request_id"],
        }
    }
}
AUTH_ERROR_RESPONSES = {
    401: {"description": "Missing, expired or invalid bearer token.", "content": _ERROR_BODY},
    403: {"description": "Authenticated, but this account may not do this (role, capability or branch scope).", "content": _ERROR_BODY},
}


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(IntegrityError, integrity_exception_handler)
    app.add_exception_handler(OverflowError, out_of_range_exception_handler)
    app.add_exception_handler(DataError, out_of_range_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)


IDEMPOTENCY_KEY_MAX = 120  # the width of every idempotency_key column


def clean_idempotency_key(*candidates) -> str | None:
    """The first non-empty key of a request (header first, then body), trimmed; None when there is none.

    A key longer than its column is a client mistake (422), never a database error: PostgreSQL refuses an oversized
    value with an internal 500, SQLite silently stores it."""
    key = next(((c or "").strip() for c in candidates if (c or "").strip()), "")
    if len(key) > IDEMPOTENCY_KEY_MAX:
        raise ApiError(422, "idempotency_key_invalid", f"The idempotency key can be at most {IDEMPOTENCY_KEY_MAX} characters.")
    return key or None
