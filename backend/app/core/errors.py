"""Uniform validation errors (422): a readable Arabic `detail` string plus a machine-readable
`errors` list. The frontend shows `detail` as-is, so it must be a plain string, not a raw
pydantic array."""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.i18n import localize_detail
from app.core.requestctx import current_request_id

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


def _field(loc) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header", "cookie")]
    return ".".join(parts)


def format_validation_errors(errors) -> dict:
    items = []
    for e in errors:
        items.append({"field": _field(e.get("loc", ())), "type": e.get("type", ""), "message": _MESSAGES.get(e.get("type", ""), _DEFAULT)})
    first = items[0] if items else None
    if first is None:
        detail = "بيانات غير صالحة"
    elif first["field"]:
        detail = f"بيانات غير صالحة: {first['field']}: {first['message']}"
    else:
        detail = f"بيانات غير صالحة: {first['message']}"
    return {"detail": detail, "errors": items}


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    content = format_validation_errors(exc.errors())
    content["request_id"] = current_request_id()
    return JSONResponse(status_code=422, content=content)


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Same JSON shape as the default handler, plus the request id for support lookups.
    Error details are translated to Arabic when the caller asked for it (see app/i18n.py);
    the English default, status codes and machine-code details are unchanged."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": localize_detail(exc.detail, request), "request_id": current_request_id()},
        headers=getattr(exc, "headers", None),
    )


async def integrity_exception_handler(request: Request, exc: IntegrityError):
    """A unique or foreign-key violation that slipped past a check-then-insert (two requests racing, a double
    click, a retry). The database constraint is the real guard; the client gets a clean 409 instead of a 500,
    and the SQL text stays in the server log only."""
    logging.getLogger("pharmacore").warning("integrity conflict on %s %s: %s", request.method, request.url.path,
                                            str(getattr(exc, "orig", exc))[:300])
    detail = "Another request changed this at the same time (duplicate or already used). Refresh and try again."
    return JSONResponse(
        status_code=409,
        content={"detail": localize_detail(detail, request), "request_id": current_request_id()},
    )


# Documented on every owner-router include in main.py (FastAPI additional-responses docs). Every
# endpoint behind those routers requires a bearer token (401) and most are role/capability gated
# (403); the JSON error body is always {"detail": str, "request_id": str} (+ "errors" on 422).
_ERROR_BODY = {
    "application/json": {
        "schema": {
            "type": "object",
            "properties": {"detail": {"type": "string"}, "request_id": {"type": "string"}},
            "required": ["detail", "request_id"],
        }
    }
}
AUTH_ERROR_RESPONSES = {
    401: {"description": "Missing, expired or invalid bearer token.", "content": _ERROR_BODY},
    403: {"description": "Authenticated, but this account may not do this (role, capability or branch scope).", "content": _ERROR_BODY},
}


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(IntegrityError, integrity_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
