"""The smoke harness asks the app about the app's own day, never about the runner's.

`deploy/write_day.py` and `deploy/production_walk.py` run on a CI runner whose clock is UTC while the backend stamps
every sale and draws every day boundary in the pharmacy's timezone (Africa/Cairo). Between 00:00 and 02:00 Cairo the
runner is still on yesterday, so a harness that computes `day = date.today()` asks the closing about a day with no
invoice in it and fails on a stack that is perfectly healthy (#1648, and the same hole in the production walk).

The app was right and the harness was wrong. These tests hold the harness to the app's calendar: the day comes from
the record the app created, or from the app's own today, and a local-clock call is never allowed to become the day a
request asks about.
"""
import datetime
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
DEPLOY = REPO / "deploy"

import sys  # noqa: E402

sys.path.insert(0, str(DEPLOY))

import harness_day  # noqa: E402

# The only places a harness may read its own clock: a fixture expiry (any future date is fine), a unique tag, and an
# elapsed timer. None of them is a day the app is asked about, which is what this file is protecting.
LOCAL_CLOCK_ALLOWED = ("expiry", "TAG", "started")
LOCAL_CLOCK = re.compile(r"date\.today\(\)|datetime\.now\(\)|utcnow\(\)")


class TheDayComesFromTheApp(unittest.TestCase):
    def test_the_day_is_the_invoices_day_not_the_runners(self):
        # a sale the Cairo app stamped at 00:16 on the 7th; the same instant is 22:16 on the 6th for a UTC runner
        sale = {"created_at": "2026-12-07T00:16:00"}
        stamped = datetime.datetime.fromisoformat(sale["created_at"])
        runner_day = (stamped - datetime.timedelta(hours=2)).date().isoformat()
        self.assertEqual(runner_day, "2026-12-06", "the UTC runner is a day behind at this hour")
        self.assertEqual(harness_day.day_of(sale), "2026-12-07")
        self.assertNotEqual(harness_day.day_of(sale), runner_day)

    def test_a_record_that_does_not_say_falls_back_to_the_apps_today(self):
        self.assertIsNone(harness_day.day_of({}))
        self.assertIsNone(harness_day.day_of(None))
        self.assertIsNone(harness_day.day_of({"created_at": "short"}))
        seen = {}

        def fetch(path):
            seen["path"] = path
            return {"day": "2026-12-07", "sales": {"invoices": 1}}

        self.assertEqual(harness_day.app_day(fetch), "2026-12-07")
        self.assertNotIn("day=", seen["path"], "the app is asked without a day, so it answers for its own today")

    def test_an_app_that_does_not_say_which_day_is_an_error_not_a_guess(self):
        with self.assertRaises(RuntimeError):
            harness_day.app_day(lambda path: {"sales": {}})


class NoHarnessBuildsADayFromItsOwnClock(unittest.TestCase):
    def test_every_local_clock_use_in_deploy_is_an_expiry_a_tag_or_a_timer(self):
        offenders = []
        harnesses = sorted(DEPLOY.rglob("*.py"))
        # a scan that read nothing proves nothing
        self.assertGreaterEqual(len(harnesses), 4, "no deploy harnesses were found to read")
        for path in harnesses:
            if path.name == "harness_day.py":
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if not LOCAL_CLOCK.search(line):
                    continue
                if any(word in line for word in LOCAL_CLOCK_ALLOWED):
                    continue
                offenders.append(f"{path.relative_to(REPO)}:{number}: {line.strip()}")
        self.assertEqual(offenders, [], "a harness is reading its own calendar; take the day from the app instead")


if __name__ == "__main__":
    unittest.main()
