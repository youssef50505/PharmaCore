"""Double-submit guard for owner-side money actions (no schema change).

A second identical request from the same person within DUP_WINDOW_SECONDS is a double-click or a retry after a
dropped connection, not a second payment: the handler returns the row the first request made instead of
creating another. Handlers run the check and the insert inside WRITE_LOCK (one process) plus a PostgreSQL
advisory lock (several workers), so two simultaneous clicks cannot both pass the check."""
import zlib
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.database import IS_SQLITE
from app.core import clock

DUP_WINDOW_SECONDS = 10


def window_start() -> datetime:
    return clock.now() - timedelta(seconds=DUP_WINDOW_SECONDS)


def pg_serialize(db, key: str) -> None:
    """Hold a transaction-scoped advisory lock for this key on PostgreSQL (released at commit/rollback)."""
    if IS_SQLITE:
        return
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": zlib.crc32(key.encode()) - 2**31})
