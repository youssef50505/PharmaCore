"""Notification list, preferences and read marks, below the notifications router.

Moved verbatim from platform/api/notifications.py; the router keeps the routes and their docstrings.
"""
from typing import Optional

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import Notification, User
from app.modules.platform.alerts import (
    MUTABLE_CATEGORIES,
    get_muted,
    scan_alerts,
    set_muted,
    visible_notifications as _visible_notifications,
)


def notifications_list(unread_only: bool, category: Optional[str], branch_id: Optional[int], db: Session, current_user: User) -> list:
    """The bell. A read, and only a read (#2423): it used to run `scan_if_due` first, so a GET wrote alerts, a retried
    or prefetched GET created them, and two workers reading the same bell stored every alert once each. The rules now
    run on their own tick in main.py, and `POST /api/notifications/scan` is the explicit way to ask for them."""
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



def notification_preferences(db: Session, current_user: User) -> dict:
    return {"muted": get_muted(db, current_user), "categories": list(MUTABLE_CATEGORIES)}



def save_notification_preferences(payload: dict, db: Session, current_user: User) -> dict:
    muted = payload.get("muted")
    if not isinstance(muted, list) or any(not isinstance(c, str) or c not in MUTABLE_CATEGORIES for c in muted):
        raise ApiError(422, "muted_invalid", "muted must be a list of: " + ", ".join(MUTABLE_CATEGORIES))
    return {"muted": set_muted(db, current_user, muted)}



def scan_now(db: Session) -> dict:
    return {"status": "ok", "created": scan_alerts(db)}



def mark_read(notif_id: int, db: Session, current_user: User) -> dict:
    n = _visible_notifications(db, current_user).filter(Notification.id == notif_id).first()
    if n:
        n.is_read = True
        db.commit()
    return {"status": "ok"}



def mark_all_read(db: Session, current_user: User) -> dict:
    ids = [n.id for n in _visible_notifications(db, current_user).filter(Notification.is_read == False).all()]  # noqa: E712
    if ids:
        db.query(Notification).filter(Notification.id.in_(ids)).update({"is_read": True}, synchronize_session=False)
        db.commit()
    return {"status": "ok"}
