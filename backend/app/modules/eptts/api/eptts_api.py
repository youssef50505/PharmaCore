"""EPTTS endpoints: local pack check, record packs of a sale, event list, sync status."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.eptts import service
from app.modules.eptts.eptts_service import CheckIn, ExportIn, PacksIn, _branch, list_events, record_sale_packs
from app.shared.pagination import MAX_LIMIT

router = APIRouter()
ROLES = ("admin", "pharmacist", "cashier")


@router.post("/api/eptts/check")
def check(payload: CheckIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(ROLES))):
    """Local check of a scanned pack. Never says EDA verified it."""
    return service.check_scan(db, payload.scan)


@router.post("/api/eptts/sales/{sale_id}/packs")
def record(sale_id: int, payload: PacksIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(ROLES))):
    return record_sale_packs(sale_id, payload, db, current_user)


@router.get("/api/eptts/status")
def status(branch_id: Optional[int] = Query(default=None), db: Session = Depends(get_db),
           current_user: User = Depends(require_roles(ROLES))):
    return service.sync_status(db, _branch(current_user, branch_id))


@router.get("/api/eptts/events")
def events(status: Optional[str] = Query(default=None), limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
           db: Session = Depends(get_db), current_user: User = Depends(require_roles(("admin", "pharmacist")))):
    return list_events(status, limit, db, current_user)


@router.post("/api/eptts/events/exported")
def exported(payload: ExportIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(("admin",)))):
    """Mark events as handed to EDA (CSV upload or the EDA agent) so they stop counting as pending."""
    return {"marked": service.mark_exported(db, payload.event_ids)}
