"""Double-submit guard for owner-side money actions (no schema change).

A second identical request from the same person within DUP_WINDOW_SECONDS is a double-click or a retry after a
dropped connection, not a second payment: the handler returns the row the first request made instead of
creating another. Handlers run the check and the insert inside WRITE_LOCK (one process) plus a PostgreSQL
advisory lock (several workers), so two simultaneous clicks cannot both pass the check."""
import random
import time
import zlib
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.database import IS_SQLITE
from app.core import clock
from app.core.errors import ApiError

DUP_WINDOW_SECONDS = 10

# How long a money writer waits for another writer on the same key before giving up. The advisory lock is
# released at commit or rollback, so a wait this long means the holder is not working: it is an abandoned
# connection or a worker that died mid-request. Waiting forever there hangs the request (and the test job that
# runs it) with nothing in the log, so the wait is bounded and the ceiling raises a named 503 instead.
SERIALIZE_WAIT_SECONDS = 60.0
_SERIALIZE_RETRY_FIRST = 0.02  # first retry after 20ms; doubles up to _SERIALIZE_RETRY_MAX, with jitter
_SERIALIZE_RETRY_MAX = 1.0


class SerializeLockTimeout(ApiError):
    """The money writer waited SERIALIZE_WAIT_SECONDS for another writer on the same record and gave up."""

    def __init__(self, key: str):
        super().__init__(503, "serialize_lock_timeout",
                         "Another request is still holding this record. Nothing was changed; try again.")
        self.key = key


def window_start() -> datetime:
    return clock.now() - timedelta(seconds=DUP_WINDOW_SECONDS)


def lock_key(key: str) -> int:
    """The advisory lock for `key`: the same int every caller already serialized on, so no key changes."""
    return zlib.crc32(key.encode()) - 2 ** 31


def pg_serialize(db, key: str) -> None:
    """Take the transaction-scoped advisory lock for this key on PostgreSQL (released at commit/rollback).

    A real concurrent writer still waits for its turn: the lock is tried again, with jittered backoff, until
    SERIALIZE_WAIT_SECONDS has passed. Only then does it raise SerializeLockTimeout, so a leaked or abandoned
    session surfaces as an error instead of a request that never returns."""
    if IS_SQLITE:
        return
    k = lock_key(key)
    deadline = time.monotonic() + SERIALIZE_WAIT_SECONDS
    wait = _SERIALIZE_RETRY_FIRST
    while True:
        if db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": k}).scalar():
            return
        left = deadline - time.monotonic()
        if left <= 0:
            raise SerializeLockTimeout(key)
        pause = min(wait, left)
        time.sleep(random.uniform(pause / 2, pause))  # jitter: waiters do not retry in lockstep
        wait = min(wait * 2, _SERIALIZE_RETRY_MAX)
