"""The suite's clock helper must leave `today()` a reader of `now()`.

Every test that drives the calendar with `mock.patch("app.core.clock.now", ...)` depends on `today()`
being `now().date()` at call time - that is what `app/core/clock.py` defines. A run started with
`python -m unittest` has no conftest, so `move_calendar` pins the clock module itself; when it pinned
`today` to a constant, those patches silently stopped moving the day, a write dated inside a closed
month landed on the moved day instead, the period guard correctly let it through, and the closed
month moved (#2144: `ClosedMonthLedgerWrites` went from 8 green to 7 red after `test_verified_vat`).

The helper is checked on a stand-in object, so this test never moves the process clock."""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import _pin_clock_module  # noqa: E402


class _Clock:
    """Stands in for `app.core.clock`: only the two functions the helper writes."""

    def now(self):
        return datetime(2026, 1, 1, 11, 0, 0)

    def today(self):
        return self.now().date()


class PinClockModule(unittest.TestCase):
    def test_today_still_reads_now_after_the_clock_is_pinned(self):
        clock = _Clock()
        _pin_clock_module(clock, date(2026, 11, 20))
        self.assertEqual(clock.today(), date(2026, 11, 20),
                         "the helper did not move the clock to the day it was given")
        clock.now = lambda: datetime(2026, 11, 25, 12, 0, 0)  # what mock.patch("app.core.clock.now") does
        self.assertEqual(clock.today(), date(2026, 11, 25),
                         "a patched now() did not move today(): the pin froze today() to a constant, so every "
                         "test that dates a write with mock.patch(\"app.core.clock.now\") writes on the wrong day")


if __name__ == "__main__":
    unittest.main()
