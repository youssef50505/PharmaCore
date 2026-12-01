"""Wait for the database at boot instead of dying when it is a few seconds late.

On a pharmacy PC the engine and PostgreSQL start together after a power cut, or the server PC wakes while the
database service is still recovering. A PostgreSQL that is still booting refuses connections for a while;
without a wait the lifespan hit that refusal and the whole process exited. This retries only the errors
`is_database_unavailable` calls an outage, for a bounded time (PHARMACORE_DB_STARTUP_WAIT_SECONDS, default 60,
0 turns it off), then lets the last error through so a database that is really gone still fails the boot.
Wrong password, missing database or any non-outage error is raised at once. SQLite needs no wait.
"""
import logging
import time
from typing import Callable

from sqlalchemy import text

from app.core.db_availability import is_database_unavailable
from app.core.envvars import env_int

logger = logging.getLogger("pharmacore")

_FATAL_HINTS = ("authentication failed", "does not exist", "no password supplied", "role ")


def wait_for_database(engine, timeout_seconds: int | None = None, interval: float = 2.0,
                      sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic) -> float:
    """Return the seconds spent waiting (0.0 when the database answered at once)."""
    if engine.dialect.name == "sqlite":
        return 0.0
    if timeout_seconds is None:
        timeout_seconds = env_int("PHARMACORE_DB_STARTUP_WAIT_SECONDS", 60, minimum=0)
    started = monotonic()
    announced = False
    while True:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return 0.0 if not announced else monotonic() - started
        except Exception as exc:
            msg = str(exc).lower()
            waited = monotonic() - started
            if (not is_database_unavailable(exc) or any(h in msg for h in _FATAL_HINTS)
                    or waited + interval > timeout_seconds):
                raise
            if not announced:
                logger.warning("database not reachable yet, waiting up to %ds for it: %s", timeout_seconds, str(exc).splitlines()[0][:200])
                announced = True
            sleep(interval)
