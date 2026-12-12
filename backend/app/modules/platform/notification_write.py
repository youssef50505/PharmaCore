"""Write one notification without letting a repeated alert turn into an error (#2423).

The unread rule alert is unique in the database (`uq_notifications_unread_alert`), so every writer that can be
reached twice has to lose that race quietly. A plain INSERT raises IntegrityError, the API answers
409 conflict_concurrent_change, and a caller that expected its own 401, its own 403 or its own saved document gets a
refusal instead. One statement, no savepoint: the payables report raises its own alert inside the request that
computes it, on a path with a pinned query budget (`tests/test_payables_aging_perf.py`).
"""
from __future__ import annotations

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import Notification
from app.models.system_audit import local_now


def insert_notification_once(db: Session, values: dict) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING (SQLite: INSERT OR IGNORE). True when this call wrote the row.

    No conflict target is named: the unique index is partial and folds a nullable column, so every unique index on
    the row is the target, which is exactly what "this alert is already on the bell" means."""
    values = dict(values, created_at=local_now())
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(Notification).values(**values).on_conflict_do_nothing()
    elif dialect == "sqlite":
        stmt = sqlite_insert(Notification).values(**values).on_conflict_do_nothing()
    else:  # a dialect with neither: let the unique index raise, the caller has no row to keep
        db.add(Notification(**values))
        db.flush()
        return True
    return db.execute(stmt).rowcount == 1
