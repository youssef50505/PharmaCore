"""Notification list, preferences and read marks."""
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.modules.platform.alerts import (
    MUTABLE_CATEGORIES,
    get_muted,
    scan_alerts,
    scan_if_due,
    set_muted,
    visible_notifications as _visible_notifications,
)
from app.core.errors import ApiError
from app.core.database import get_db
from app.models import Notification, User
from app.core.security import get_current_user, require_roles

router = APIRouter()


@router.get("/api/notifications")
def list_notifications(
    unread_only: bool = Query(default=False),
    category: Optional[str] = Query(default=None, pattern="^[a-z_]{1,40}$"),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scan_if_due(db)
    q = _visible_notifications(db, current_user, branch_id).order_by(Notification.created_at.desc(), Notification.id.desc())
    if unread_only:
        q = q.filter(Notification.is_read == False)
    if category:
        q = q.filter(Notification.category == category)
    return [
        {
            "id": n.id,
            "title_en": n.title_en,
            "title_ar": n.title_ar,
            "message_en": n.message_en,
            "message_ar": n.message_ar,
            "category": n.category,
            "severity": n.severity,
            "is_read": n.is_read,
            "branch_id": n.branch_id,
            "created_at": n.created_at.isoformat(),
        }
        for n in q.limit(120).all()
    ]


@router.get("/api/notifications/preferences")
def get_notification_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return {"muted": get_muted(db, current_user), "categories": list(MUTABLE_CATEGORIES)}


@router.put("/api/notifications/preferences")
def put_notification_preferences(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mute alert types for yourself only. Other users and the alert rules themselves are not affected."""
    muted = payload.get("muted")
    if not isinstance(muted, list) or any(not isinstance(c, str) or c not in MUTABLE_CATEGORIES for c in muted):
        raise ApiError(422, "muted_invalid", "muted must be a list of: " + ", ".join(MUTABLE_CATEGORIES))
    return {"muted": set_muted(db, current_user, muted)}


@router.post("/api/notifications/scan")
def scan_notifications_now(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Run the alert rules now (low stock, expiry, overdue payables, shift cash difference)."""
    return {"status": "ok", "created": scan_alerts(db)}


@router.post("/api/notifications/{notif_id}/read")
def mark_notification_read(
    notif_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    n = _visible_notifications(db, current_user).filter(Notification.id == notif_id).first()
    if n:
        n.is_read = True
        db.commit()
    return {"status": "ok"}


@router.post("/api/notifications/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ids = [n.id for n in _visible_notifications(db, current_user).filter(Notification.is_read == False).all()]  # noqa: E712
    if ids:
        db.query(Notification).filter(Notification.id.in_(ids)).update({"is_read": True}, synchronize_session=False)
        db.commit()
    return {"status": "ok"}
