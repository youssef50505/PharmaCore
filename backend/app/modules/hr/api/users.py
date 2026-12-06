"""Employees and user accounts: list, create, edit, permissions, salary history."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.database import WRITE_LOCK, get_db
from app.models import User
from app.schemas import PermissionOverridesUpdate, UserCreate, UserUpdate
from app.core.security import require_capability
from app.modules.hr import users_service as svc
# These names lived here before the rules moved to users_service; they stay importable from the router.
from app.modules.hr.users_service import EMPLOYMENT_FIELDS, employment_view, user_etag  # noqa: F401

router = APIRouter()


@router.get("/api/users")
def list_users(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    return svc.list_users(db, current_user, limit, offset)


@router.post("/api/users")
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    return svc.create_user(db, payload, current_user)


@router.get("/api/users/{user_id}/salary-history")
def salary_history(
    user_id: int,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    return svc.salary_history(db, user_id, current_user, limit, offset)


@router.put("/api/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:  # tag check and write are one step (row lock on PostgreSQL, process lock on SQLite)
        return svc.update_user_locked(user_id, payload, db, current_user, if_match)


@router.put("/api/users/{user_id}/permissions")
def update_user_permissions(
    user_id: int,
    payload: PermissionOverridesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Per-employee permission overrides on top of the role. Deny beats allow, allow beats the role default."""
    return svc.update_user_permissions(db, user_id, payload, current_user)


@router.get("/api/users/{user_id}")
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """One employee by id, or 404. Declared after /{user_id}/salary-history so that path still wins."""
    return svc.get_user(db, current_user, user_id)

