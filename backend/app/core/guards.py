"""In-process guard for expensive owner operations (data export, report/audit exports).

Two limits, one shared instance for every export endpoint because they all compete for the
same server resources (CPU, IO, the backup lock):

- Concurrency: one export at a time process-wide; a second caller gets 409. Exports are
  heavy and serialized anyway, so this stops pileups from double-clicks and parallel tabs.
- Burst rate: a user may start at most BURST exports per WINDOW seconds (default 10/60,
  env-tunable); beyond that they get 429 with Retry-After (RFC 6585). This bounds scripted
  hammering without blocking legitimate quick sequences (CSV then XLSX, or re-exporting
  after changing a setting), which the test suite exercises.

Every caller is an authenticated admin on their own server and the login throttle already
covers unauthenticated abuse, so a generous burst limit plus strict serialization is the
right balance for a single-process deployment. The server is single-process (the backup
scheduler and sweepers already assume that); on multi-worker deploys this still bounds
each worker."""
import threading
import time
from collections import deque

from fastapi import Depends

from app.core.errors import ApiError

from app.core.envvars import env_float, env_int
from app.models import User
from app.core.security import get_current_user


class ExpensiveOpGuard:
    def __init__(self, name: str, burst: int, window_sec: float):
        self.name = name
        self.burst = burst
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._starts: dict[int, deque] = {}

    def acquire(self, user_id: int) -> None:
        now = time.monotonic()
        # forget users whose burst window has fully expired; their memory can no longer
        # affect any decision and would otherwise sit there forever
        expired = [uid for uid, dq in self._starts.items() if not dq or now - dq[-1] >= self.window_sec]
        for uid in expired:
            del self._starts[uid]
        starts = self._starts.setdefault(user_id, deque())
        while starts and now - starts[0] >= self.window_sec:
            starts.popleft()
        if len(starts) >= self.burst:
            retry = max(1, int(self.window_sec - (now - starts[0])) + 1)
            raise ApiError(
                429, "export_rate_limited",
                "Too many exports in a short time. Please wait and try again.",
                headers={"Retry-After": str(retry)},
            )
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, "export_in_progress", "Another export is running right now. Try again in a moment.")
        starts.append(now)

    def release(self) -> None:
        self._lock.release()

    def reset(self) -> None:
        """Tests only: clear the rate memory. Never clears a held lock."""
        self._starts.clear()


# one shared instance: every export endpoint competes for the same server resources
export_guard = ExpensiveOpGuard(
    "exports",
    burst=env_int("PHARMACORE_EXPORT_BURST", 10, minimum=1),
    window_sec=env_float("PHARMACORE_EXPORT_WINDOW_SEC", 60, minimum=1),
)


def export_guard_dependency(current_user: User = Depends(get_current_user)):
    """Acquire the shared export guard for the duration of the request (released after the response)."""
    export_guard.acquire(current_user.id)
    try:
        yield
    finally:
        export_guard.release()
