"""ETA e-receipt endpoints: readiness, status and receipt preview."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.core.security import require_roles
from app.modules.finance import einvoice_service as svc
from app.modules.finance.einvoice_service import ETA_STATUS_BUCKETS  # noqa: F401  (kept importable from the router)
from app.modules.finance.einvoice_service import _resolve_branch  # noqa: F401  (kept importable from the router)

router = APIRouter()

EINVOICE_ROLES = ("admin", "pharmacist")


@router.get("/api/einvoice/status")
def get_einvoice_status(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    return svc.einvoice_status(db, branch_id, current_user)


@router.get("/api/einvoice/queue")
def list_queue(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    return svc.list_queue(db, status, limit, branch_id, current_user)


@router.get("/api/einvoice/pending-config")
def list_pending_config(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """The sales waiting for the e-invoice setup, named and paged. Read-only: the fix is the setup, not the row."""
    return svc.pending_config_sales(db, page, page_size, branch_id, current_user)


@router.post("/api/einvoice/queue/{outbox_id}/reissue")
def reissue_receipt(
    outbox_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Re-issue an invalid receipt after the cause was fixed. The old row is kept as superseded."""
    return svc.reissue_receipt(db, outbox_id, request, current_user)


@router.post("/api/einvoice/run-now")
def run_now(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Run one queue cycle right away (the background worker does the same on a timer)."""
    return svc.run_now(db, request, current_user)


@router.get("/api/einvoice/sales/{sale_id}/payload")
def get_sale_einvoice_payload(
    sale_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Preview of the ETA receipt for a sale. The real chain value (previousUUID) is set when it is queued."""
    return svc.sale_payload(db, sale_id, request, current_user)
