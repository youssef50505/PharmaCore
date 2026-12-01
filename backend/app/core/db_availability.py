"""Tell "the database is not reachable" apart from a bug, so a POS terminal can wait instead of showing a crash.

On a LAN pharmacy the PostgreSQL server restarts, the server PC sleeps or the network blips. The API process
stays up and used to answer a bare 500, which a terminal cannot tell from a programming error. These answer 503
with Retry-After (RFC 9110 section 15.6.4), which a client may retry for reads and must handle for writes.
"""
from typing import Optional

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, PendingRollbackError, TimeoutError as PoolTimeoutError

RETRY_AFTER_SECONDS = 5

# SQLSTATE classes that mean "cannot talk to the server right now": 08 connection exception, 57P admin/crash
# shutdown and "cannot connect now", 53300 too many connections, 53200 out of memory.
_OUTAGE_PREFIXES = ("08", "57P")
_OUTAGE_CODES = {"53300", "53200"}

UNAVAILABLE_BODY = {
    "code": "database_unavailable",
    "detail": "قاعدة البيانات مش متاحة دلوقتي. استنى كام ثانية وجرّب تاني. لو كنت بتحفظ عملية، اتأكد إنها اتسجلت قبل ما تكررها. (Database temporarily unavailable)",
}


DISK_FULL_BODY = {
    "code": "disk_full",
    "detail": "الهارد ممتلئ، مفيش مساحة تكفي لحفظ العملية دي. فضّي مساحة على الجهاز اللي عليه البرنامج (امسح ملفات أو انقل النسخ الاحتياطية القديمة) وبعدين جرّب تاني. العملية ماتسجلتش. (Disk full: the operation was not saved)",
}


def _chain(exc: BaseException):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def is_database_unavailable(exc: BaseException) -> bool:
    """True when the error means the database server (or the connection pool) cannot serve right now."""
    for e in _chain(exc):
        if isinstance(e, PoolTimeoutError):
            return True
        if isinstance(e, PendingRollbackError) and "reconnect until invalid transaction" in str(e).lower():
            # the connection was invalidated by a database restart earlier in this same request and the session was
            # used again: the same outage seen a second time, not a bug (found by the PostgreSQL-restart drill)
            return True
        if isinstance(e, DBAPIError):
            if e.connection_invalidated:
                return True
            orig = getattr(e, "orig", None)
            code: Optional[str] = getattr(orig, "pgcode", None)
            if code:
                return code.startswith(_OUTAGE_PREFIXES) or code in _OUTAGE_CODES
            # no SQLSTATE: psycopg2 reports a failed connect (refused, timeout, host down) this way
            if isinstance(e, (OperationalError, InterfaceError)):
                msg = str(orig or e).lower()
                if "database is locked" in msg:
                    return True  # SQLite busy: also "try again in a moment"
                return any(s in msg for s in ("connection", "could not connect", "server closed", "timeout", "terminating", "ssl syscall", "no route", "network"))
    return False


def is_disk_full(exc: BaseException) -> bool:
    """True when a write failed because the disk (or the SQLite file size limit) is full.

    Not an outage to wait out: retrying changes nothing until someone frees space, so it gets its own answer."""
    import errno

    for e in _chain(exc):
        if isinstance(e, OSError) and e.errno == errno.ENOSPC:
            return True
        if isinstance(e, DBAPIError):
            orig = getattr(e, "orig", None)
            if getattr(orig, "pgcode", None) == "53100":  # PostgreSQL disk_full
                return True
            msg = str(orig or e).lower()
            if "database or disk is full" in msg or "no space left on device" in msg or "could not extend file" in msg:
                return True
    return False
