"""The stuck-run watchdog cancels a run only when every running job has gone quiet, and says which and why.

On 2026-12-06 two runs held every CI slot for two hours with their jobs marked in_progress on a runner that had
gone away and no log lines at all. The sweep must catch exactly that shape and must never touch a run that is
still writing logs, or one that is simply young.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("stuck_run_watchdog", ROOT / "scripts" / "stuck_run_watchdog.py")
watchdog = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(watchdog)

NOW = dt.datetime(2026, 12, 6, 9, 0, tzinfo=dt.timezone.utc)


def iso(minutes_ago: float) -> str:
    return (NOW - dt.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(minutes_old: float = 120, branch: str = "main", run_id: int = 1) -> dict:
    return {
        "id": run_id,
        "name": "CI",
        "head_branch": branch,
        "head_sha": "d031cfbc1234567890",
        "created_at": iso(minutes_old),
        "html_url": f"https://github.com/o/r/actions/runs/{run_id}",
    }


def job(name: str = "backend tests (py3.13 shard 1/3)", started_minutes_ago: float = 115, last_log=None) -> dict:
    return {
        "name": name,
        "status": "in_progress",
        "started_at": iso(started_minutes_ago),
        "last_log_at": iso(last_log) if last_log is not None else None,
    }


class Decide(unittest.TestCase):
    def test_a_run_whose_running_jobs_have_been_quiet_for_25_minutes_is_cancelled(self):
        reason = watchdog.decide(run(), [job(last_log=25), job("postgres suite (shard 5/8)", last_log=40)], NOW)
        self.assertIsNotNone(reason)
        self.assertIn("2 job(s) in progress with no log line for 20+ minutes", reason)
        self.assertIn("backend tests (py3.13 shard 1/3)", reason)

    def test_a_job_that_has_written_nothing_at_all_counts_from_its_start(self):
        """The real shape: the runner never attached, so there is no log blob and no Last-Modified."""
        reason = watchdog.decide(run(), [job(started_minutes_ago=115, last_log=None)], NOW)
        self.assertIsNotNone(reason)

    def test_a_run_with_one_job_still_writing_logs_is_left_alone(self):
        """Below the ceiling, one job that is writing means the run is alive: leave it."""
        jobs = [job(last_log=45), job("postgres suite (shard 5/8)", last_log=2)]
        self.assertIsNone(watchdog.decide(run(minutes_old=30), jobs, NOW))

    def test_the_shape_that_hung_main_is_cancelled_by_rule_two(self):
        """14 jobs in progress, 13 of them silent for two hours and one still writing: the run cannot finish."""
        jobs = [job(f"postgres suite (shard {n}/8)", started_minutes_ago=120, last_log=None) for n in range(1, 14)]
        jobs.append(job("compose-smoke", started_minutes_ago=120, last_log=1))
        reason = watchdog.decide(run(minutes_old=125), jobs, NOW)
        self.assertIsNotNone(reason)
        self.assertTrue(reason.startswith("rule 2 -"), reason)
        self.assertIn("13 of its 14 job(s) in progress have written nothing", reason)

    def test_rule_two_waits_for_the_ceiling(self):
        """45 minutes is still inside the longest job timeout plus margin, so a writing job saves the run."""
        jobs = [job(started_minutes_ago=45, last_log=None), job("compose-smoke", started_minutes_ago=45, last_log=1)]
        self.assertIsNone(watchdog.decide(run(minutes_old=45), jobs, NOW))
        self.assertIsNotNone(watchdog.decide(run(minutes_old=55), jobs, NOW))

    def test_rule_one_is_named_when_every_job_has_gone_quiet(self):
        reason = watchdog.decide(run(), [job(last_log=30)], NOW)
        self.assertTrue(reason.startswith("rule 1 -"), reason)

    def test_a_run_younger_than_20_minutes_is_never_touched(self):
        self.assertIsNone(watchdog.decide(run(minutes_old=10), [job(started_minutes_ago=9, last_log=None)], NOW))

    def test_a_run_with_nothing_in_progress_is_left_alone(self):
        queued = {"name": "desktop", "status": "queued", "started_at": None, "last_log_at": None}
        self.assertIsNone(watchdog.decide(run(), [queued], NOW))
        self.assertIsNone(watchdog.decide(run(), [], NOW))

    def test_a_finished_job_does_not_hold_the_run(self):
        done = {"name": "secret-scan", "status": "completed", "started_at": iso(115), "last_log_at": None}
        self.assertIsNotNone(watchdog.decide(run(), [done, job(last_log=30)], NOW))


class Report(unittest.TestCase):
    def test_the_report_names_every_cancelled_run_and_why(self):
        reason = watchdog.decide(run(), [job(last_log=30)], NOW)
        body = watchdog.cancellation_report([(run(run_id=47620125086), reason)])
        self.assertIn("cancelled 1 run(s)", body)
        self.assertIn("47620125086", body)
        self.assertIn("d031cfbc", body)
        self.assertIn("no log line for 20+ minutes", body)

    def test_the_report_says_which_rule_cancelled_each_run(self):
        rule_one = watchdog.decide(run(run_id=1), [job(last_log=30)], NOW)
        rule_two_jobs = [job(f"postgres suite (shard {n}/8)", started_minutes_ago=120, last_log=None) for n in (1, 2)]
        rule_two_jobs.append(job("compose-smoke", started_minutes_ago=120, last_log=1))
        rule_two = watchdog.decide(run(minutes_old=125, run_id=2), rule_two_jobs, NOW)
        body = watchdog.cancellation_report([(run(run_id=1), rule_one), (run(minutes_old=125, run_id=2), rule_two)])
        self.assertIn("Rule 1:", body)
        self.assertIn("Rule 2:", body)
        self.assertIn("rule 1 - ", body)
        self.assertIn("rule 2 - ", body)

    def test_the_report_says_so_when_a_run_on_main_was_cancelled(self):
        reason = watchdog.decide(run(), [job(last_log=30)], NOW)
        body = watchdog.cancellation_report([(run(branch="main", run_id=2), reason)])
        self.assertIn("A run on `main` is cancelled like any other", body)

    def test_a_pull_request_run_report_does_not_claim_main_was_touched(self):
        reason = watchdog.decide(run(branch="fix/x", run_id=3), [job(last_log=30)], NOW)
        body = watchdog.cancellation_report([(run(branch="fix/x", run_id=3), reason)])
        self.assertNotIn("A run on `main` is cancelled like any other", body)


if __name__ == "__main__":
    unittest.main()
