"""The three answers a fan-in check can give about its shards (#1848).

A cancelled shard is not a failed test. When the fan-in job answered with two states, a run whose shards were all
cancelled read as a red check: the pull request looked like it had a failing test, nobody had run one, and the
person reading it went looking for a bug that did not exist. These tests pin the third answer, and pin that it is
never green.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import ci_shard_verdict as shard  # noqa: E402


def job(name, conclusion, status="completed"):
    return {"name": name, "conclusion": conclusion, "status": status}


FOUR = ["backend tests (py3.12 shard %d/4)" % n for n in (1, 2, 3, 4)]


class VerdictTest(unittest.TestCase):
    def test_all_shards_green_is_passed(self):
        state, message = shard.verdict([job(n, "success") for n in FOUR])
        self.assertEqual(state, shard.PASSED, message)
        self.assertIn("passed", message)

    def test_skipped_shards_are_passed_when_nothing_of_theirs_changed(self):
        state, message = shard.verdict([job(n, "skipped") for n in FOUR])
        self.assertEqual(state, shard.PASSED, message)
        self.assertIn("skipped", message)

    def test_a_real_failure_is_failed_and_says_which_shard(self):
        jobs = [job(n, "success") for n in FOUR]
        jobs[1] = job(FOUR[1], "failure")
        state, message = shard.verdict(jobs)
        self.assertEqual(state, shard.FAILED, message)
        self.assertIn("failed", message)
        self.assertIn(FOUR[1], message)
        self.assertNotIn("inconclusive", message)

    def test_a_cancelled_shard_is_inconclusive_not_failed(self):
        jobs = [job(n, "success") for n in FOUR]
        jobs[2] = job(FOUR[2], "cancelled")
        state, message = shard.verdict(jobs)
        self.assertEqual(state, shard.INCONCLUSIVE, message)
        self.assertIn("inconclusive: 1 of 4 shards cancelled", message)
        self.assertFalse(message.startswith("failed"), "a cancelled shard must not read as a failing test")
        self.assertNotIn("shards failed", message)

    def test_every_shard_cancelled_is_inconclusive_with_the_count(self):
        state, message = shard.verdict([job(n, "cancelled") for n in FOUR])
        self.assertEqual(state, shard.INCONCLUSIVE, message)
        self.assertIn("inconclusive: 4 of 4 shards cancelled", message)

    def test_a_failure_outranks_a_cancelled_shard_but_the_cancelled_one_is_still_counted(self):
        jobs = [job(FOUR[0], "failure"), job(FOUR[1], "cancelled"), job(FOUR[2], "success"), job(FOUR[3], "skipped")]
        state, message = shard.verdict(jobs)
        self.assertEqual(state, shard.FAILED, message)
        self.assertIn("1 more cancelled", message)

    def test_a_shard_that_never_finished_is_inconclusive(self):
        jobs = [job(n, "success") for n in FOUR[:3]] + [job(FOUR[3], None, status="in_progress")]
        state, message = shard.verdict(jobs)
        self.assertEqual(state, shard.INCONCLUSIVE, message)
        self.assertIn("never finished", message)

    def test_no_shard_job_found_is_inconclusive(self):
        state, message = shard.verdict([])
        self.assertEqual(state, shard.INCONCLUSIVE, message)
        self.assertIn("no shard job", message)


class ExitCodeTest(unittest.TestCase):
    """Only `passed` exits 0: the job's conclusion is what branch protection reads."""

    def _run(self, jobs=None, boom=False):
        original = shard.fetch_jobs

        def fake(repo, run_id, token, prefix):
            if boom:
                raise OSError("network down")
            return jobs

        shard.fetch_jobs = fake
        try:
            return shard.main(["--repo", "o/r", "--run-id", "1", "--prefix", "backend tests (py3.12 shard"])
        finally:
            shard.fetch_jobs = original

    def test_green_shards_exit_zero(self):
        self.assertEqual(self._run([job(n, "success") for n in FOUR]), 0)

    def test_cancelled_shards_exit_non_zero(self):
        self.assertNotEqual(self._run([job(n, "cancelled") for n in FOUR]), 0)

    def test_a_failure_exits_non_zero(self):
        self.assertNotEqual(self._run([job(FOUR[0], "failure")]), 0)

    def test_an_unreadable_run_exits_non_zero_rather_than_passing(self):
        self.assertNotEqual(self._run(boom=True), 0)


if __name__ == "__main__":
    unittest.main()
