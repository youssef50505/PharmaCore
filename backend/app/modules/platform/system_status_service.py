"""System health, diagnostics bundle and first-day checklist, below the admin router.

Moved verbatim from platform/api/system_status_router.py; the router keeps the routes and their docstrings.
"""
import json
import os

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core import clock
from app.core.security import log_audit
from app.models import User
from app.modules.platform.diagnostics import build_bundle


INBOX_MAX_BYTES = 5 * 1024 * 1024
INBOX_REQUIRED_SECTIONS = {"versions", "config", "database"}


def diagnostics_bundle_view(request: Request, db: Session, current_user: User) -> Response:
    from datetime import datetime
    origins: list[str] = []
    for m in request.app.user_middleware:  # the origins the running app was configured with
        if m.cls.__name__ == "CORSMiddleware":
            origins = list(m.kwargs.get("allow_origins", []))
    bundle = build_bundle(db, request.app.version, origins)
    log_audit(db, "DIAGNOSTICS_DOWNLOADED", "system", details="diagnostics bundle downloaded", user=current_user)
    db.commit()
    name = f"pharmacore-diagnostics-{clock.now().strftime('%Y%m%d-%H%M%S')}.json"
    return Response(content=json.dumps(bundle, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})



async def diagnostics_inbox_receiver(request: Request):
    inbox = (os.getenv("PHARMACORE_DIAGNOSTICS_INBOX_DIR") or "").strip()
    if not inbox:
        return Response(status_code=404)
    body = await request.body()
    from app.core.errors import ApiError
    if len(body) > INBOX_MAX_BYTES:
        raise ApiError(413, "diagnostics_too_large", "Diagnostics bundle is too large.")
    try:
        bundle = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "diagnostics_invalid", "Not a diagnostics bundle.")
    if not isinstance(bundle, dict) or not INBOX_REQUIRED_SECTIONS <= set(bundle.keys()):
        raise ApiError(400, "diagnostics_invalid", "Not a diagnostics bundle.")
    from pathlib import Path
    inbox_dir = Path(inbox)
    inbox_dir.mkdir(parents=True, exist_ok=True)
    name = f"pharmacore-diagnostics-{clock.now().strftime('%Y%m%d-%H%M%S-%f')}.json"
    (inbox_dir / name).write_bytes(body)
    return {"ok": True, "received": name}

