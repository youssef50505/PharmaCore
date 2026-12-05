"""Scan-based stock count routes: the logic lives in `app.modules.inventory.count_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.access import require_page_roles
from app.core.security import require_roles
from app.models import User
from app.modules.inventory import count_service as svc
from app.shared.pagination import MAX_LIMIT

router = APIRouter()
_ROLES = ["admin", "pharmacist", "inventory_manager"]


class CountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    branch_id: Optional[int] = None
    note: str = Field(default="", max_length=255)


class CountScan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    barcode: str = Field(min_length=1, max_length=80)
    batch_number: str = Field(default="", max_length=80)
    quantity: int = Field(default=1, ge=0, le=100000)   # whole boxes
    loose_quantity: int = Field(default=0, ge=0, le=100000)  # tablets of an opened box, counted beside the boxes
    mode: str = Field(default="add", pattern="^(add|set)$")

    @model_validator(mode="after")
    def _add_needs_units(self):
        if self.mode == "add" and self.quantity < 1 and self.loose_quantity < 1:
            raise ValueError("quantity must be at least 1 when adding")
        return self


@router.post("/api/inventory/counts")
def open_count(payload: CountCreate, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.create_count(db, current_user, payload.branch_id, payload.note)


@router.get("/api/inventory/counts")
def list_counts(status: str = Query(default="", pattern="^(|open|awaiting_approval|applied|cancelled)$"), limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
                offset: int = Query(default=0, ge=0), db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.list_counts(db, current_user, status, limit, offset)


@router.get("/api/inventory/counts/{count_id}")
def count_detail(count_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.count_detail(db, current_user, count_id)


@router.post("/api/inventory/counts/{count_id}/scan")
def scan(count_id: int, payload: CountScan, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.scan(db, current_user, count_id, payload.barcode, payload.batch_number, payload.quantity, payload.mode,
                    payload.loose_quantity)


@router.delete("/api/inventory/counts/{count_id}/lines/{batch_id}")
def remove_line(count_id: int, batch_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.remove_line(db, current_user, count_id, batch_id)


@router.post("/api/inventory/counts/{count_id}/apply")
def apply_count(count_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.apply(db, current_user, count_id)


@router.post("/api/inventory/counts/{count_id}/cancel")
def cancel_count(count_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("inventory", _ROLES))):
    return svc.cancel(db, current_user, count_id)


class CountReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=255)


@router.post("/api/inventory/counts/{count_id}/approve")
def approve_count(count_id: int, payload: CountReview = CountReview(), db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    return svc.approve(db, current_user, count_id, payload.note)


@router.post("/api/inventory/counts/{count_id}/reject")
def reject_count(count_id: int, payload: CountReview = CountReview(), db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    return svc.reject(db, current_user, count_id, payload.note)
