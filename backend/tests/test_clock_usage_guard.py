"""Ratchet: backend code must use app.clock (pharmacy timezone), not the server clock.

date.today() / datetime.now() follow the server timezone (UTC in Docker and Vercel), so between
22:00 and 24:00 UTC (midnight to 2 AM in Cairo) they give the wrong day: expense dates, expiry
cutoffs, the year in INV-/CN-/TR- numbers around New Year.

LEGACY lists the calls that existed when this guard was added. The count per file may only go
down: lowering or deleting an entry never fails the test, so a clock swap can merge without touching it.
New code must not add any.
No database needed.
"""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
PATTERN = re.compile(r"\bdate\.today\(\)|\bdatetime\.now\((?!\s*timezone\.utc)|\bdatetime\.utcnow\(\)|\bdatetime\.today\(\)")
LEGACY = {
    "services.py": 4,
    "routers/core.py": 8,
    "routers/operations.py": 5,
    "routers/admin.py": 5,
    "routers/returns.py": 2,
}


def counts():
    out = {}
    for p in sorted(APP.rglob("*.py")):
        rel = p.relative_to(APP).as_posix()
        if rel == "clock.py":
            continue
        n = len(PATTERN.findall(p.read_text(encoding="utf-8")))
        if n:
            out[rel] = n
    return out


class ClockUsageGuard(unittest.TestCase):
    def test_no_new_server_clock_calls(self):
        found = counts()
        grew = {f: (n, LEGACY.get(f, 0)) for f, n in found.items() if n > LEGACY.get(f, 0)}
        self.assertEqual(grew, {}, "new date.today()/datetime.now() calls: use app.clock.today()/now() instead. (found, allowed)")


if __name__ == "__main__":
    unittest.main()
