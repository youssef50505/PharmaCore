"""Owner KPI dashboard numbers (read only, owner only). Refunds count negative on the day they were made."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.core.security import require_roles
from app.modules.analytics import owner_kpi_service as svc

router = APIRouter()


@router.get("/api/kpi/owner")
def owner_kpi(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return svc.owner_kpi(db, branch_id, current_user)


@router.get("/api/kpi/owner-digest")
def owner_digest(
    period: str = Query(default="daily", pattern="^(daily|weekly)$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Read-only daily/weekly digest for the owner: sales, drawer variance, low stock,
    expiring soon, pending approvals. Drives the digest page/print view."""
    return svc.owner_digest(db, period, branch_id, current_user)
