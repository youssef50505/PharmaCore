"""A hang below Python has to leave a stack in the log, and only where it is worth the risk (#1374).

The signal-based per-test timeout cannot fire while the main thread is blocked inside a database driver or a
C extension, so a hang of that shape shows up as a test name and then silence. faulthandler is the only
instrument that sees it. It is scoped: off by default, on only in the PostgreSQL shard where the hangs
happened, and a single dump rather than a repeating timer, because a dump that can crash a job is worse than
a hang the postgres log can already describe.
"""
import faulthandler
import os
import re
import unittest
from pathlib import Path

CONFTEST = (Path(__file__).resolve().parent / "conftest.py").read_text()
CI = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml").read_text()


def jobs() -> dict:
    body = CI.split("\njobs:\n", 1)[1]
    blocks = re.findall(r"(?m)^  ([A-Za-z][\w-]*):\n(.*?)(?=^  [A-Za-z][\w-]*:\n|\Z)", body, re.S)
    assert blocks, "could not parse jobs out of ci.yml"
    return dict(blocks)


class StallInstrumentation(unittest.TestCase):
    def test_the_dump_is_off_unless_a_run_asks_for_it(self):
        """A dump that can crash a job must never be on by default."""
        self.assertIn('os.environ.get("PHARMACORE_TEST_STALL_DUMP_SECONDS", "0")', CONFTEST,
                      "the stall dump is no longer off by default")

    def test_it_is_a_single_dump_not_a_repeating_timer(self):
        self.assertIn("dump_traceback_later", CONFTEST)
        self.assertNotIn("repeat=True", CONFTEST,
                         "the dump repeats again: every repeat is another walk of every thread's stack")

    def test_the_dump_goes_to_the_real_stderr(self):
        """pytest's captured stderr is a temp file that dies with the test."""
        self.assertIn("sys.__stderr__", CONFTEST)
        self.assertRegex(CONFTEST, r"dump_traceback_later\([^)]*file=_STALL_STREAM")

    def test_only_the_postgres_shard_turns_it_on(self):
        every = jobs()
        self.assertIn("PHARMACORE_TEST_STALL_DUMP_SECONDS", every["postgres-suite"],
                      "the postgres shard no longer asks for the dump, so the next stall is silent again")
        carrying = sorted(name for name, text in every.items() if "PHARMACORE_TEST_STALL_DUMP_SECONDS" in text)
        self.assertEqual(carrying, ["postgres-suite"],
                         f"the dump is enabled in jobs that have never hung: {carrying}")
        seconds = int(re.search(r"PHARMACORE_TEST_STALL_DUMP_SECONDS=(\d+)", every["postgres-suite"]).group(1))
        self.assertGreaterEqual(
            seconds, 600,
            "the dump fires inside a healthy shard: a healthy postgres shard takes three to six minutes, and a "
            "dump must only ever happen in a run that is already stuck",
        )

    def test_the_clock_runs_per_test_not_per_session(self):
        """#2529: armed once for the session, the timer measured elapsed time rather than a stall.

        A shard that was merely slow - six suites at once, a loaded runner - got a dump on a run that was
        progressing the whole time, and the dump landed wherever a thread happened to be. Three PostgreSQL
        jobs died that way in one evening, two of them with SIGSEGV, and a re-run went green."""
        configure = CONFTEST.split("def pytest_configure", 1)[1].split("pytest_runtest_protocol", 1)[0]
        self.assertNotIn(
            "dump_traceback_later(", configure,
            "the dump is armed once for the whole session again: on a slow shard it fires on a healthy run",
        )
        protocol = CONFTEST.split("def pytest_runtest_protocol", 1)[1].split("def pytest_unconfigure", 1)[0]
        self.assertIn("dump_traceback_later(", protocol, "the dump is not armed around the test at all")
        self.assertIn("finally:", protocol, "a test that raises must still disarm the timer")
        self.assertGreaterEqual(
            protocol.count("cancel_dump_traceback_later()"), 2,
            "the timer is not disarmed when the test ends, so the next test inherits the previous deadline",
        )

    def test_it_is_on_when_the_variable_is_set(self):
        if int(os.environ.get("PHARMACORE_TEST_STALL_DUMP_SECONDS", "0")) > 0:
            self.assertTrue(faulthandler.is_enabled(), "the variable is set but faulthandler is not enabled")
