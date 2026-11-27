"""Backend code must use app.core.clock (pharmacy timezone), never the server clock.

date.today() / datetime.now() follow the server timezone (UTC in Docker and Vercel), so between
22:00 and 24:00 UTC (midnight to 2 AM in Cairo) they give the wrong day: expense dates, expiry
cutoffs, the year in INV-/CN-/TR- numbers around New Year. Use clock.today() / clock.now().
Timezone-aware UTC (datetime.now(timezone.utc), e.g. token expiry) is fine. No database needed.
"""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
PATTERN = re.compile(r"\bdate\.today\(\)|\bdatetime\.now\((?!\s*timezone\.utc)|\bdatetime\.utcnow\(\)|\bdatetime\.today\(\)")


class ClockUsageGuard(unittest.TestCase):
    def test_app_never_reads_the_server_clock(self):
        found = {}
        for p in sorted(APP.rglob("*.py")):
            rel = p.relative_to(APP).as_posix()
            if p.name == "clock.py":
                continue
            hits = [i for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if PATTERN.search(line)]
            if hits:
                found[rel] = hits
        self.assertEqual(found, {}, "use app.core.clock.today()/now() instead (file: line numbers)")


if __name__ == "__main__":
    unittest.main()
