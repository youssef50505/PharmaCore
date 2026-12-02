"""EPTTS endpoints: local pack check, record packs of a sale, event list, sync status."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.database import get_db
from app.core.permissions import is_owner
from app.core.security import in_own_branch, require_roles
from app.models import EpttsEvent, Sale, User
from app.modules.eptts import service
from app.modules.eptts.gs1 import Gs1Error, public_reason
from app.shared.pagination import MAX_LIMIT

router = APIRouter()
ROLES = ("admin", "pharmacist", "cashier")


class CheckIn(BaseModel):
    scan: str = Field(min_length=1, max_length=200)


class PackIn(BaseModel):
    scan: str = Field(min_length=1, max_length=200)
    sale_item_id: Optional[int] = None
    units: int = Field(default=0, ge=0, le=1000)


class PacksIn(BaseModel):
    packs: list[PackIn] = Field(min_length=1, max_length=200)


class ExportIn(BaseModel):
    event_ids: list[int] = Field(min_length=1, max_length=1000)


def _branch(current_user: User, branch_id: Optional[int]) -> Optional[int]:
    if is_owner(current_user.role):
        return branch_id
    if not current_user.branch_id:
        raise ApiError(403, "branch_unlinked", "Your account is not linked to a branch.")
    return current_user.branch_id


@router.post("/api/eptts/check")
def check(payload: CheckIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(ROLES))):
    """Local check of a scanned pack. Never says EDA verified it."""
    return service.check_scan(db, payload.scan)


@router.post("/api/eptts/sales/{sale_id}/packs")
def record(sale_id: int, payload: PacksIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(ROLES))):
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
    if sale.status != "completed":
        raise ApiError(400, "sale_not_completed", "Packs can only be recorded on a completed sale.")
    try:
        rows = service.record_packs(db, sale_id, [p.model_dump() for p in payload.packs])
    except (Gs1Error, ValueError) as exc:
        db.rollback()
        raise ApiError(422, "eptts_invalid", public_reason(exc))
    return {"recorded": len(rows)}


@router.get("/api/eptts/status")
def status(branch_id: Optional[int] = Query(default=None), db: Session = Depends(get_db),
           current_user: User = Depends(require_roles(ROLES))):
    return service.sync_status(db, _branch(current_user, branch_id))


@router.get("/api/eptts/events")
def events(status: Optional[str] = Query(default=None), limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
           db: Session = Depends(get_db), current_user: User = Depends(require_roles(("admin", "pharmacist")))):
    q = db.query(EpttsEvent)
    b = _branch(current_user, None)
    if b is not None:
        q = q.filter(EpttsEvent.branch_id == b)
    if status:
        q = q.filter(EpttsEvent.status == status)
    return {"items": [
        {"id": e.id, "type": e.event_type, "gtin": e.gtin, "serial": e.serial, "batch": e.batch, "units": e.units,
         "sale_id": e.sale_id, "status": e.status, "occurred_at": e.occurred_at.isoformat() if e.occurred_at else None}
        for e in q.order_by(EpttsEvent.id.desc()).limit(limit).all()
    ]}


@router.post("/api/eptts/events/exported")
def exported(payload: ExportIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(("admin",)))):
    """Mark events as handed to EDA (CSV upload or the EDA agent) so they stop counting as pending."""
    return {"marked": service.mark_exported(db, payload.event_ids)}
