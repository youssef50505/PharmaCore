"""One clock for the whole backend.

PharmaCore stores naive datetimes that mean wall-clock time in the pharmacy's
timezone (default Africa/Cairo). Day boundaries (shifts, daily closing, reports,
attendance) use the same zone, no matter what timezone the server process runs
in (Docker and Vercel run in UTC).

Override with the PHARMACORE_TZ environment variable (IANA name).
Use now() / today() instead of datetime.now() / date.today().
"""
import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Africa/Cairo"


def _load() -> ZoneInfo:
    name = os.environ.get("PHARMACORE_TZ", "").strip() or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except Exception as exc:  # unknown name or missing tz database
        raise RuntimeError(f"Invalid PHARMACORE_TZ '{name}': {exc}") from exc


APP_TZ = _load()


def now() -> datetime:
    """Current wall-clock time in the app timezone, naive (this is what the DB stores)."""
    return datetime.now(APP_TZ).replace(tzinfo=None)


def today() -> date:
    return now().date()


def to_local_naive(v: datetime) -> datetime:
    """Aware datetimes are converted to app-local wall time; naive ones are assumed already local."""
    if v.tzinfo is None:
        return v
    return v.astimezone(APP_TZ).replace(tzinfo=None)


def utc_now_aware() -> datetime:
    return datetime.now(timezone.utc)


def from_timestamp(ts: float) -> datetime:
    """A file or epoch timestamp as naive wall-clock time in the app timezone (not the server's)."""
    return datetime.fromtimestamp(ts, APP_TZ).replace(tzinfo=None)
