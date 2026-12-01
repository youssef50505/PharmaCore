"""Controlled-drug register routes: the logic lives in `app.modules.catalog.controlled_service`."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.catalog import controlled_service
from app.schemas import ControlledDispensingIn
from app.shared.pagination import MAX_LIMIT

router = APIRouter()


@router.get("/api/controlled/register")
def controlled_register(
    medicine_id: Optional[int] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    missing_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Every movement of controlled medicines with the running balance; sale entries carry the prescription details."""
    return controlled_service.register(db, current_user, medicine_id, branch_id, date_from, date_to, limit, offset, missing_only)


@router.post("/api/controlled/dispensing")
def record_dispensing(
    payload: ControlledDispensingIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist"])),
):
    """Record who a controlled medicine on a sale was dispensed to and the prescription it came with."""
    return controlled_service.record_dispensing(payload, db, current_user)
