"""Notification list, preferences and read marks."""
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.platform.notifications_service import (
    mark_all_read,
    mark_read,
    notification_preferences,
    notifications_list,
    save_notification_preferences,
    scan_now,
)

router = APIRouter()


@router.get("/api/notifications")
def list_notifications(
    unread_only: bool = Query(default=False),
    category: Optional[str] = Query(default=None, pattern="^[a-z_]{1,40}$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return notifications_list(unread_only, category, branch_id, db, current_user)


@router.get("/api/notifications/preferences")
def get_notification_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return notification_preferences(db, current_user)


@router.put("/api/notifications/preferences")
def put_notification_preferences(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mute alert types for yourself only. Other users and the alert rules themselves are not affected."""
    return save_notification_preferences(payload, db, current_user)


@router.post("/api/notifications/scan")
def scan_notifications_now(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Run the alert rules now (low stock, expiry, overdue payables, shift cash difference)."""
    return scan_now(db)


@router.post("/api/notifications/{notif_id}/read")
def mark_notification_read(
    notif_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return mark_read(notif_id, db, current_user)


@router.post("/api/notifications/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return mark_all_read(db, current_user)
