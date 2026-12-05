"""Audit trail viewer and export."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import User
from app.core.security import require_roles
from app.modules.platform import audit_service as svc
from app.modules.platform.audit_service import AUDIT_GROUPS  # noqa: F401  (kept importable from the router)

router = APIRouter()


@router.get("/api/security/audit-logs")
def list_audit_logs(
    limit: int = Query(default=80, ge=1, le=250),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|error|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    before_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return svc.list_audit_logs(db, limit, action, group, username, severity, q, date_from, date_to, branch_id, session_id, before_id)


@router.get("/api/security/audit-logs/verify")
def verify_audit_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Replay the audit hash chain: any edit, delete or reorder of a sealed row fails the check.
    Rows from before migration 0020 are unsealed and reported as legacy. Owner only."""
    return svc.verify_audit_logs(db)


@router.get("/api/security/audit-logs/export")
def export_audit_logs(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|error|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    limit: int = Query(default=5000, ge=1, le=20000),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
    _guard: None = Depends(export_guard_dependency)):
    """Download the audit trail (same filters as the viewer) as CSV or Excel. Admin only."""
    return svc.export_audit_logs(db, fmt, lang, action, group, username, severity, q, date_from, date_to, branch_id,
                                 session_id, limit, request, current_user)
