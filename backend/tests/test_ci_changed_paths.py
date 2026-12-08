"""The path classification behind CI's `changes` job (#1755).

The CI lane asks one question before it spends runners: does this run have anything under `backend/`, `frontend/`,
`desktop/`, or a docker file to cover? These tests drive the answer directly, because the failure that matters is not
"a docs pull request ran too many jobs" - it is "a pull request that changed code ran too few". So every case below
that is not positively irrelevant has to come back `run_all`.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import ci_changed_paths as paths  # noqa: E402


class ClassifyTest(unittest.TestCase):
    def test_docs_and_markdown_run_nothing_heavy(self):
        flags = paths.classify(["docs/architecture/api-overview.md", "README.md", "docs/screenshots/sale.png"])
        self.assertEqual(
            flags,
            {"backend": False, "frontend": False, "desktop": False, "docker": False, "run_all": False},
            "a docs-only diff must not take the heavy jobs",
        )

    def test_each_tree_turns_on_its_own_flag(self):
        for path, flag in (
            ("backend/app/modules/pos/sales_service.py", "backend"),
            ("frontend/src/modules/pos/pages/POSPage.tsx", "frontend"),
            ("desktop/main.js", "desktop"),
            ("docker-compose.yml", "docker"),
            ("deploy/smoke.sh", "docker"),
        ):
            flags = paths.classify([path])
            self.assertTrue(flags[flag], f"{path} did not set {flag}")
            self.assertFalse(flags["run_all"], f"{path} is a known tree and must not force the whole matrix")

    def test_a_path_nobody_classified_fails_open(self):
        for path in ("pyproject.toml", "Makefile", "logo.png", "newdir/thing.txt", ".github/workflows/ci.yml"):
            flags = paths.classify(["docs/readme.md", path])
            self.assertTrue(flags["run_all"], f"{path} did not force the whole matrix")

    def test_an_empty_diff_fails_open(self):
        self.assertTrue(paths.classify([])["run_all"], "an unreadable diff must run everything")

    def test_a_workflow_change_always_runs_the_whole_matrix(self):
        flags = paths.classify([".github/workflows/ci.yml"])
        self.assertTrue(flags["run_all"], "a change to CI itself must be tested by the whole matrix")

    def test_code_and_docs_together_still_run_the_code(self):
        flags = paths.classify(["docs/notes.md", "backend/tests/test_x.py"])
        self.assertTrue(flags["backend"])
        self.assertFalse(flags["frontend"])
        self.assertFalse(flags["run_all"], "a known tree plus docs is not a reason to run everything")


class MainTest(unittest.TestCase):
    def test_a_push_to_main_and_the_nightly_always_run_the_whole_matrix(self):
        for event in ("push", "schedule"):
            with tempfile.NamedTemporaryFile("w+", suffix=".out") as handle:
                os.environ["GITHUB_OUTPUT"] = handle.name
                try:
                    self.assertEqual(paths.main(["--event", event]), 0)
                finally:
                    del os.environ["GITHUB_OUTPUT"]
                written = Path(handle.name).read_text()
            self.assertIn("run_all=true", written, f"a {event} run must cover the whole matrix")

    def test_a_merge_queue_entry_is_classified_like_a_pull_request(self):
        """A queue entry has a real diff, so it must not be forced into the main matrix.

        Treated as "not a pull request" it answers run_all, and every entry would pay for the eight-shard postgres
        matrix and the main-only jobs: the queue would cost more than the serialised merges it replaces.
        """
        original = paths.changed_paths
        paths.changed_paths = lambda base, head: ["docs/notes.md"]
        try:
            with tempfile.NamedTemporaryFile("w+", suffix=".out") as handle:
                os.environ["GITHUB_OUTPUT"] = handle.name
                try:
                    self.assertEqual(
                        paths.main(["--event", "merge_group", "--base", "a" * 40, "--head", "b" * 40]), 0
                    )
                finally:
                    del os.environ["GITHUB_OUTPUT"]
                written = Path(handle.name).read_text()
        finally:
            paths.changed_paths = original
        self.assertIn("run_all=false", written, "a merge queue entry with a docs-only diff ran the whole matrix")

    def test_a_pull_request_with_no_readable_diff_runs_everything(self):
        with tempfile.NamedTemporaryFile("w+", suffix=".out") as handle:
            os.environ["GITHUB_OUTPUT"] = handle.name
            try:
                self.assertEqual(paths.main(["--event", "pull_request", "--base", "", "--head", ""]), 0)
            finally:
                del os.environ["GITHUB_OUTPUT"]
            written = Path(handle.name).read_text()
        for line in ("backend=true", "frontend=true", "desktop=true", "docker=true", "run_all=true"):
            self.assertIn(line, written)


if __name__ == "__main__":
    unittest.main()
