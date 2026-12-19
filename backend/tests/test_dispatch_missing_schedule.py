"""The dispatch-on-miss sweep fires only when a schedule created no run at all, and says so when it cannot.

On 2026-12-08 the scheduler stopped delivering for fourteen hours and nothing in the repo noticed. The sweep must
catch the smallest case it exists for - a scheduled workflow with no run since its last fire - and it must stay
silent when a run exists, whatever that run's status is, or one slow queue turns into a dispatch every fifteen
minutes.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "dispatch_missing_schedule", ROOT / "scripts" / "dispatch_missing_schedule.py"
)
sweep = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(sweep)

# 2026-12-08 06:00Z: the morning the Nightly 03:17Z run was missing and the CI 00:00Z run never existed either.
NOW = dt.datetime(2026, 12, 8, 6, 0, tzinfo=dt.timezone.utc)
NIGHTLY = next(s for s in sweep.SCHEDULES if s.file == "nightly.yml")


def run(
    hours_ago: float, status: str = "completed", created_at: str | None = None, event: str = "schedule"
) -> dict:
    stamp = created_at or (NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"id": 1, "status": status, "created_at": stamp, "conclusion": None, "event": event}


class TheSweepFiresOnTheCaseItExistsFor(unittest.TestCase):
    def test_a_schedule_with_no_run_since_its_last_fire_is_dispatched(self):
        self.assertTrue(sweep.missing(NIGHTLY, sweep.created_times([]), NOW))

    def test_a_run_from_before_the_window_does_not_count(self):
        # Yesterday's 03:17Z run is not today's: the window opened 90 minutes before today's fire.
        old = run(0, created_at="2026-12-07T03:20:00Z")
        self.assertTrue(sweep.missing(NIGHTLY, sweep.created_times([old]), NOW))

    def test_the_window_opens_ninety_minutes_before_the_fire(self):
        self.assertEqual(
            sweep.window_start(NIGHTLY, NOW).strftime("%Y-%m-%dT%H:%MZ"),
            "2026-12-08T01:47Z",
        )


class TheSweepStaysSilentWhenARunExists(unittest.TestCase):
    def test_a_queued_run_is_an_answer(self):
        # The storm this guards against: a queued run has not finished, so a status filter would miss it and the
        # next sweep, fifteen minutes later, would dispatch a duplicate.
        queued = run(0, status="queued", created_at="2026-12-08T03:20:00Z")
        self.assertFalse(sweep.missing(NIGHTLY, sweep.created_times([queued]), NOW))

    def test_every_status_counts(self):
        for status in ("queued", "in_progress", "completed", "cancelled", "waiting", "skipped"):
            with self.subTest(status=status):
                created = run(0, status=status, created_at="2026-12-08T03:20:00Z")
                self.assertEqual(len(sweep.created_times([created])), 1)
                self.assertFalse(sweep.missing(NIGHTLY, sweep.created_times([created]), NOW))

    def test_a_late_run_inside_the_grace_window_counts(self):
        # GitHub delivered the 03:17Z cron at 02:00Z-adjacent slowness before; anything inside the window is an
        # answer, because the alternative is a duplicate run for a schedule that did fire.
        late = run(0, created_at="2026-12-08T02:00:00Z")
        self.assertFalse(sweep.missing(NIGHTLY, sweep.created_times([late]), NOW))


class APushRunIsNotTheScheduledRun(unittest.TestCase):
    def test_a_push_run_does_not_answer_a_missed_cron(self):
        # CodeQL scans the whole tree on its cron and only the touched language on a push, so thirty push runs
        # are not the nightly scan. Counting them would leave the whole-tree scan permanently missing.
        codeql = next(schedule for schedule in sweep.SCHEDULES if schedule.file == "codeql.yml")
        pushes = [run(0, event="push", created_at="2026-12-08T05:30:00Z") for _ in range(30)]
        self.assertTrue(sweep.missing(codeql, sweep.created_times(pushes), NOW))

    def test_the_sweep_s_own_dispatch_counts_as_the_answer(self):
        dispatched = run(0, status="queued", event="workflow_dispatch", created_at="2026-12-08T05:55:00Z")
        codeql = next(schedule for schedule in sweep.SCHEDULES if schedule.file == "codeql.yml")
        self.assertFalse(sweep.missing(codeql, sweep.created_times([dispatched]), NOW))


class TheSweepSaysSoWhenItCannotDispatch(unittest.TestCase):
    def test_the_summary_names_a_failed_dispatch(self):
        rows = [
            {
                "schedule": NIGHTLY,
                "window_start": sweep.window_start(NIGHTLY, NOW),
                "runs_seen": 0,
                "action": "dispatch FAILED",
                "error": "HTTP 403 Resource not accessible by integration",
            }
        ]
        summary = sweep.summary_markdown(rows)
        self.assertIn("Dispatch failed", summary)
        self.assertIn("nightly.yml", summary)
        self.assertIn("HTTP 403", summary)

    def test_the_summary_says_nothing_to_do_when_a_run_exists(self):
        rows = [
            {
                "schedule": NIGHTLY,
                "window_start": sweep.window_start(NIGHTLY, NOW),
                "runs_seen": 1,
                "action": "already created, nothing to do",
            }
        ]
        summary = sweep.summary_markdown(rows)
        self.assertNotIn("Dispatch failed", summary)
        self.assertIn("nothing to do", summary)


class TheThreeSchedulesThatCarryWhatAPullRequestCannot(unittest.TestCase):
    def test_the_sweep_covers_the_nightly_suite_the_alone_sweep_and_codeql(self):
        self.assertEqual(
            sorted(schedule.file for schedule in sweep.SCHEDULES),
            ["codeql.yml", "nightly.yml", "tests-alone.yml"],
        )


if __name__ == "__main__":
    unittest.main()
