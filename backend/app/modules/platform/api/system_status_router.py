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


@router.get("/api/admin/first-day")
def first_day(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only, read-only checklist for a new installation (same checks as scripts/go_live_check.py, plus staff and branches)."""
    return first_day_checklist(db, dict(os.environ))
