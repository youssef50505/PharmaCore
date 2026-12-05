"""Weekly shift rota per employee. The owner edits it; every employee can read their own slots.
Two slots of one employee must not overlap (409). Softer problems come back as warnings:
a slot on the employee's weekly day off, a slot on a day of approved leave (for the week asked),
and a week with more hours than the limit."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import WRITE_LOCK, get_db
from app.models import User
from app.modules.hr import rota_service as svc
# These names lived here before the rules moved to rota_service; tests and callers still import them from the router.
from app.modules.hr.rota_service import DAY_NAMES, MAX_WEEK_HOURS, WEEK_MINUTES, _overlaps, _span, compare_rows  # noqa: F401
from app.core.security import get_current_user, require_roles

router = APIRouter()
owner_only = require_roles(["admin"])
TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"


class RotaIn(BaseModel):
    user_id: int
    weekday: int = Field(ge=0, le=6)
    start_time: str = Field(pattern=TIME_RE)
    end_time: str = Field(pattern=TIME_RE)
    note: str = Field(default="", max_length=120)


class RotaPatch(BaseModel):
    weekday: Optional[int] = Field(default=None, ge=0, le=6)
    start_time: Optional[str] = Field(default=None, pattern=TIME_RE)
    end_time: Optional[str] = Field(default=None, pattern=TIME_RE)
    note: Optional[str] = Field(default=None, max_length=120)


@router.get("/api/rota")
def list_rota(user_id: Optional[int] = Query(default=None), week_start: Optional[date] = Query(default=None),
              db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return svc.list_week(db, user_id, week_start)


@router.get("/api/rota/mine")
def my_rota(week_start: Optional[date] = Query(default=None), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return svc.list_week(db, current_user.id, week_start)


@router.post("/api/rota")
def create_slot(payload: RotaIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        return svc.create_slot(db, payload, request, current_user)


@router.put("/api/rota/{entry_id}")
def update_slot(entry_id: int, payload: RotaPatch, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        return svc.update_slot(db, entry_id, payload, request, current_user)


@router.delete("/api/rota/{entry_id}")
def delete_slot(entry_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return svc.delete_slot(db, entry_id, request, current_user)


class CopyIn(BaseModel):
    # copy one employee's whole week to another employee, or one day of an employee to other days
    from_user_id: int
    to_user_id: Optional[int] = None
    from_weekday: Optional[int] = Field(default=None, ge=0, le=6)
    to_weekdays: list[int] = Field(default_factory=list, max_length=6)
    replace: bool = False


@router.post("/api/rota/copy")
def copy_slots(payload: CopyIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Employee to employee: `to_user_id` (their slots must not overlap, or pass replace=true to clear them first).
    Day to days: `from_weekday` + `to_weekdays` for the same employee (replace=true clears those target days first)."""
    with WRITE_LOCK:
        return svc.copy_slots(db, payload, request, current_user)


class SyncIn(BaseModel):
    user_id: int
    direction: str = Field(pattern="^(rota_to_off|off_to_rota)$")


@router.post("/api/rota/sync-weekly-off")
def sync_weekly_off(payload: SyncIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """rota_to_off: the employee's weekly day off becomes every weekday with no slot (needs at least one slot and one free day).
    off_to_rota: delete the slots that fall on the employee's current weekly day off."""
    with WRITE_LOCK:
        return svc.sync_weekly_off(db, payload, request, current_user)


@router.get("/api/rota/compare")
def compare_with_actual(month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"), grace: int = Query(default=10, ge=0, le=120),
                        db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return compare_rows(db, month, grace)
