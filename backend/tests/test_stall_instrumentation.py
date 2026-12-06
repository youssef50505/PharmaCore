"""A hang below Python has to leave a stack in the log, or the next one costs another run (#1374).

The signal-based per-test timeout cannot fire while the main thread is blocked inside a database driver or a
C extension, so a hang of that shape shows up as a test name and then silence. conftest turns faulthandler on
with a repeating timer for exactly that case; these guards keep it on.
"""
import faulthandler
import re
import unittest
from pathlib import Path

CONFTEST = (Path(__file__).resolve().parent / "conftest.py").read_text()


class StallInstrumentation(unittest.TestCase):
    def test_faulthandler_is_on_for_this_session(self):
        self.assertTrue(
            faulthandler.is_enabled(),
            "faulthandler is off: a test blocked below Python will hang to the job's wall with no stack in the log",
        )

    def test_the_dump_runs_on_a_timer_and_repeats(self):
        """A single dump is not enough: a stall that outlives one dump has to keep showing where it is."""
        self.assertRegex(
            CONFTEST,
            r"dump_traceback_later\([^)]*repeat=True",
            "the stall dump does not repeat, so a long hang only shows one early stack",
        )

    def test_the_dump_goes_to_the_real_stderr(self):
        """pytest's captured stderr is buffered in Python; a process killed at its wall never flushes it."""
        self.assertIn("sys.__stderr__", CONFTEST)
        self.assertRegex(CONFTEST, r"dump_traceback_later\([^)]*file=_STALL_STREAM")

    def test_the_dump_is_tunable_and_cleaned_up(self):
        self.assertIn("PHARMACORE_TEST_STALL_DUMP_SECONDS", CONFTEST)
        self.assertIn("cancel_dump_traceback_later", CONFTEST)
