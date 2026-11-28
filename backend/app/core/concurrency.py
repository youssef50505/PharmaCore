"""Lost-update protection (If-Match / ETag, RFC 9110 section 13.1.1) without a version column.

The tag is a keyed hash (HMAC with the app secret) of the fields a person can edit. Keyed, so a
manager who may not see a field (salary) cannot guess it by hashing candidates against the tag.
`If-Match` is optional: no header keeps the old last-write-wins behaviour for scripts.
"""
import hashlib
import hmac
import json
import logging
import time
from contextlib import contextmanager
from typing import Iterable, Optional

from sqlalchemy import text

from app.core.database import IS_SQLITE, WRITE_LOCK
from app.core.security import SECRET_KEY

PRECONDITION_DETAIL = "السجل اتعدّل من شخص تاني بعد ما فتحته. حدّث الصفحة وجرّب تاني."


def _plain(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def make_etag(obj, fields: Iterable[str]) -> str:
    raw = json.dumps([_plain(getattr(obj, k, None)) for k in fields], ensure_ascii=False, separators=(",", ":"), default=str)
    mac = hmac.new(str(SECRET_KEY).encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return '"' + mac[:16] + '"'


def if_match_ok(header: Optional[str], current: str) -> bool:
    """Strong comparison: a W/ tag never matches, `*` matches any existing record, a list is allowed."""
    if header is None:
        return True
    parts = [p.strip() for p in header.split(",") if p.strip()]
    return "*" in parts or current in parts


@contextmanager
def advisory_write_lock(db, namespace_key: int):
    """Serialize critical write sections: process-local RLock on SQLite, pg_advisory_xact_lock on PostgreSQL."""
    bind = getattr(db, "bind", None)
    if bind is None and hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:
            bind = None
    dialect_name = getattr(getattr(bind, "dialect", None), "name", None)
    if dialect_name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": int(namespace_key)})
        yield
        return
    if dialect_name == "sqlite" or IS_SQLITE:
        with WRITE_LOCK:
            yield
        return
    with WRITE_LOCK:
        yield


# Fixed key for the one-time boot work (create tables, seed). Distinct from the per-feature keys passed to advisory_write_lock.
BOOTSTRAP_LOCK_KEY = 0x50484152  # "PHAR"
logger = logging.getLogger("pharmacore")


@contextmanager
def bootstrap_lock(engine, key: int = BOOTSTRAP_LOCK_KEY, timeout_seconds: float = 120.0):
    """Let only one worker run the boot work (create_all, migrations helpers, seed) at a time.

    With `uvicorn --workers N` every worker runs the lifespan at once. On a fresh PostgreSQL database
    that makes CREATE TABLE collide (`pg_type_typname_nsp_index` duplicate key) and all but one worker
    crash. A session-level advisory lock on its own connection makes the workers take turns; the later
    ones find the work done (every step is idempotent). The lock is tied to the connection, so a worker
    that dies releases it. SQLite and a single process need nothing: no-op.
    """
    if engine.dialect.name != "postgresql":
        yield
        return
    conn = engine.connect()
    try:
        conn.exec_driver_sql("SET lock_timeout = 0")
        deadline = time.monotonic() + timeout_seconds
        while not conn.exec_driver_sql("SELECT pg_try_advisory_lock(%s)", (int(key),)).scalar():
            conn.rollback()  # do not sit in an open transaction while waiting
            if time.monotonic() > deadline:
                raise RuntimeError("Another PharmaCore worker has held the startup lock for too long; check the database server.")
            time.sleep(0.2)
        conn.commit()
        try:
            yield
        finally:
            try:
                conn.exec_driver_sql("SELECT pg_advisory_unlock(%s)", (int(key),))
                conn.commit()
            except Exception:
                logger.warning("could not release the startup advisory lock; it is freed when the connection closes", exc_info=True)
    finally:
        conn.close()
