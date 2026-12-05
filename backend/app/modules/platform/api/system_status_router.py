import os

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.platform.go_live import first_day_checklist
from app.modules.platform.integrity import build_report
from app.modules.platform.system_status import build_status
from app.modules.platform.system_status_service import diagnostics_bundle_view, diagnostics_inbox_receiver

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
    return diagnostics_bundle_view(request, db, current_user)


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
    return await diagnostics_inbox_receiver(request)


@router.get("/api/admin/first-day")
def first_day(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only, read-only checklist for a new installation (same checks as scripts/go_live_check.py, plus staff and branches)."""
    return first_day_checklist(db, dict(os.environ))
