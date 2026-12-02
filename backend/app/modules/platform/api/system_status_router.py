import json
import os

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.modules.platform.diagnostics import build_bundle
from app.modules.platform.go_live import first_day_checklist
from app.core.security import log_audit, require_roles
from app.modules.platform.integrity import build_report
from app.modules.platform.system_status import build_status
from app.core import clock

router = APIRouter()


@router.get("/api/admin/system-status")
def system_status(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only health numbers for the System Health panel."""
    return build_status(db)


@router.get("/api/admin/data-integrity")
def data_integrity(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only, read-only scan for inconsistent owner-side data. Lists counts and sample ids; changes nothing."""
    return build_report(db)


@router.get("/api/admin/diagnostics")
def diagnostics_bundle(request: Request, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only download: one JSON file (versions, config flags without secrets, last backup, recent errors,
    integrity summary) to attach to a support request. Read-only apart from one audit row."""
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


INBOX_MAX_BYTES = 5 * 1024 * 1024
INBOX_REQUIRED_SECTIONS = {"versions", "config", "database"}


@router.post("/api/diagnostics/inbox")
async def diagnostics_inbox(request: Request):
    """Receiver for a diagnostics bundle upload. OFF unless PHARMACORE_DIAGNOSTICS_INBOX_DIR is set.

    Pharmacies never send anything on their own; this endpoint exists so a future support
    deployment (or a troubleshooting laptop on the LAN) can receive the exact bundle the
    owner saved with 'share diagnostics'. No account, no auth: it only accepts the strict
    bundle shape (a JSON object with the fixed sections, <= 5 MB), stores it in the inbox
    directory and returns ok. When the env var is unset it answers 404 like any unknown
    route, so a normal pharmacy install exposes nothing new.
    """
    inbox = (os.getenv("PHARMACORE_DIAGNOSTICS_INBOX_DIR") or "").strip()
    if not inbox:
        from app.core.errors import ApiError
        raise ApiError(404, "not_found", "Not found.")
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


@router.get("/api/admin/first-day")
def first_day(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only, read-only checklist for a new installation (same checks as scripts/go_live_check.py, plus staff and branches)."""
    return first_day_checklist(db, dict(os.environ))
