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
#
# The point of the ceiling is to fail honestly well before the client gives up, not to wait as long as we can.
# The app gives every write 60 seconds before it aborts the request and tells the person the money may have
# moved (#1374 family); a ceiling equal to that clock meant the honest message was the one case nobody ever
# saw, and the fallback invited the retry that walks back into the same held lock. Twenty seconds is far past
# any real holder - a live writer finishes in milliseconds - and leaves the message room to arrive.
# `test_the_ceiling_fails_before_the_client_gives_up` pins the two clocks against each other.
SERIALIZE_WAIT_SECONDS = 20.0
_SERIALIZE_RETRY_FIRST = 0.02  # first retry after 20ms; doubles up to _SERIALIZE_RETRY_MAX, with jitter
_SERIALIZE_RETRY_MAX = 1.0


# The record a person is told is busy, in their own words: English first, Arabic second, {ref} is the number
# that identifies it. The developer key ("expense:12:3", "rota-write") is the lock, not a label, and it never
# reaches the sentence: "this record" makes the person hunt for which one.
SERIALIZE_WHAT = {
    "drawer": ("the drawer of branch {ref}", "درج الفرع {ref}"),
    "shift": ("shift {ref}", "الشفت {ref}"),
    "payroll": ("the payroll month {ref}", "شهر الرواتب {ref}"),
    "advance": ("the advance of employee {ref}", "سلفة الموظف {ref}"),
    "expenses": ("the expenses of branch {ref}", "مصروفات الفرع {ref}"),
    "rota": ("the rota", "جدول الورديات"),
    "advances": ("the advances list", "قائمة السلف"),
    "leaves": ("the leaves list", "قائمة الأجازات"),
}


class SerializeLockTimeout(ApiError):
    """The money writer waited SERIALIZE_WAIT_SECONDS for another writer on the same record and gave up.

    `kind` and `ref` name the record the way the person knows it - the drawer of branch 3, the payroll month
    2026-11 - and the Arabic sentence is built here rather than translated from the English one, because the
    label has to read naturally in both.
    """

    def __init__(self, key: str, kind: str | None = None, ref=None):
        en, ar = SERIALIZE_WHAT.get(kind or "", (None, None))
        if en is None:
            # nothing to name: the dictionary in app/core/i18n.py translates this sentence as it always has
            super().__init__(503, "serialize_lock_timeout",
                             "Another request is still holding this record. Nothing was changed; try again.")
        else:
            # "try again" alone is useless when the holder is an abandoned session: the lock stays held until
            # that connection dies, so the second try fails the same way. Name what to do when it repeats.
            record_en, record_ar = en.format(ref=ref), ar.format(ref=ref)
            super().__init__(503, "serialize_lock_timeout",
                             f"Another request is still working on {record_en}. Nothing was changed; try again. "
                             f"If this keeps happening, tell the owner that {record_en} is stuck.",
                             detail_ar=f"طلب تاني لسه شغال على {record_ar}. مفيش حاجة اتغيرت؛ جرّب تاني. "
                                       f"لو اتكرر، قول للمالك إن {record_ar} واقف.")
        self.key = key
        self.kind = kind
        self.ref = ref


def window_start() -> datetime:
    return clock.now() - timedelta(seconds=DUP_WINDOW_SECONDS)


def lock_key(key: str) -> int:
    """The advisory lock for `key`: the same int every caller already serialized on, so no key changes."""
    return zlib.crc32(key.encode()) - 2 ** 31


def pg_serialize(db, key: str, kind: str | None = None, ref=None) -> None:
    """Take the transaction-scoped advisory lock for this key on PostgreSQL (released at commit/rollback).

    A real concurrent writer still waits for its turn: the lock is tried again, with jittered backoff, until
    SERIALIZE_WAIT_SECONDS has passed. Only then does it raise SerializeLockTimeout, so a leaked or abandoned
    session surfaces as an error instead of a request that never returns. `kind` and `ref` name the record in
    the person's words for that error; the key is the lock, not a label."""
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
            raise SerializeLockTimeout(key, kind, ref)
        pause = min(wait, left)
        time.sleep(random.uniform(pause / 2, pause))  # jitter: waiters do not retry in lockstep
        wait = min(wait * 2, _SERIALIZE_RETRY_MAX)
