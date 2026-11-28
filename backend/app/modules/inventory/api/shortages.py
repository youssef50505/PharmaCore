"""Shortage Radar and Chronic Patient Refill Radar: HTTP routes only. The rules live in `app.modules.inventory.shortage_service`."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.inventory import shortage_service as svc
from app.modules.inventory.shortage_schemas import ShortageCreate, ShortageUpdate
from app.modules.inventory.shortage_service import SHORTAGE_ROLES

router = APIRouter()


@router.get("/api/shortages")
def list_shortages(
    status: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    search: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    return svc.list_shortages(db, current_user, status, branch_id, search, limit, offset)


@router.post("/api/shortages")
def create_shortage(
    payload: ShortageCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    return svc.create_shortage(db, current_user, payload)


@router.patch("/api/shortages/{shortage_id}")
def update_shortage(
    shortage_id: int,
    payload: ShortageUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    return svc.update_shortage(db, current_user, shortage_id, payload)


@router.get("/api/shortages/refills-due")
def list_refills_due(
    days: int = Query(default=7, ge=0, le=90),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    return svc.list_refills_due(db, current_user, days, branch_id)
