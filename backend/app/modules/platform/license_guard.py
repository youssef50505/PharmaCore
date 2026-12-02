"""Read-only mode when the license does not allow writes (only when PHARMACORE_LICENSE_MODE=enforce).

Reads, printing, sign-in, setup, the license screens, backups, restores and exports always work: a lapsed
license must never hold pharmacy data hostage or stop the owner from fixing the license. Everything else that
changes data answers 403 `license_read_only` until a valid license is installed.
"""
from starlette.responses import JSONResponse

from app.core.errors import error_body
from app.modules.platform import license_service

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
ALWAYS_ALLOWED_PREFIXES = ("/api/auth/", "/api/setup/", "/api/license/", "/api/security/")
# the sign-in session heartbeat and screen lock only; correcting a session rewrites attendance and payroll hours, so it is a write
ALWAYS_ALLOWED_PATHS = frozenset({"/api/sessions/heartbeat", "/api/sessions/lock", "/api/sessions/unlock"})

READ_ONLY_DETAIL = (
    "الترخيص منتهي أو غير مفعّل: البرنامج في وضع القراءة فقط. فعّل ترخيصًا ساريًا للمتابعة. "
    "(License expired or missing: the app is read-only. Install a valid license to continue.)"
)


def blocks_write(method: str, path: str, status) -> bool:
    if method.upper() in SAFE_METHODS or not path.startswith("/api/"):
        return False
    if path.startswith(ALWAYS_ALLOWED_PREFIXES) or path in ALWAYS_ALLOWED_PATHS:
        return False
    return not status.writable


class LicenseGuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in SAFE_METHODS:
            return await self.app(scope, receive, send)
        if license_service.license_mode() == "off":
            return await self.app(scope, receive, send)
        status = license_service.get_status()
        if blocks_write(scope["method"], scope["path"], status):
            body = error_body(403, READ_ONLY_DETAIL, "license_read_only", license_state=status.state)
            return await JSONResponse(status_code=403, content=body)(scope, receive, send)
        return await self.app(scope, receive, send)
