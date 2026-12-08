"""The guard that keeps agent and bot identities off main.

557 commits on main carry an author email that resolves to no GitHub account, so they count for nobody. The
rule is in AGENTS.md; the guard is backend/scripts/check_commit_authors.py, run on every push to main. These
cases are what it must do: fire on the identity it exists to catch, and stay silent on the three developers
who are allowed to push.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scripts.check_commit_authors import ALLOWED, offenders  # noqa: E402

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "check_commit_authors.py"


class CommitAuthorGuard(unittest.TestCase):
    def test_it_fires_on_the_agent_identity(self):
        """The smallest case it must catch: a commit authored by an agent address."""
        self.assertEqual(offenders(["agent@instinct.com"]), ["agent@instinct.com"])

    def test_it_stays_silent_on_the_three_developers(self):
        """The healthy case: every allowed address, in any order and any case, passes."""
        self.assertEqual(offenders(sorted(ALLOWED)), [])
        self.assertEqual(offenders([e.upper() for e in ALLOWED]), [])

    def test_it_names_only_the_addresses_that_are_wrong(self):
        emails = ["yhsn50505@gmail.com", "agent@instinct.com", "  Agent@Instinct.com  ", ""]
        self.assertEqual(offenders(emails), ["agent@instinct.com"])


class TheRangeIsThePushNotTheHistory(unittest.TestCase):
    """A push is judged over the commits it added, not over the history behind it.

    The range arrives as one string, `<before>..<after>`. Reading it as two revisions asks git for the union
    of both histories, which is every commit on main, so the guard fired on the 557 old agent commits it
    exists to leave alone and every push to main went red.
    """

    def _repo(self, authors):
        """A throwaway repository whose commits carry the given author emails, oldest first."""
        tmp = tempfile.mkdtemp()
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
               "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00"}
        git = lambda *a: subprocess.run(["git", *a], cwd=tmp, env=env, check=True, capture_output=True, text=True)
        git("init", "-q", "-b", "main")
        shas = []
        for number, email in enumerate(authors):
            git("-c", "user.name=PharmaCore", "-c", "user.email=" + email,
                "commit", "-q", "--allow-empty", "-m", "commit %d" % number)
            shas.append(git("rev-parse", "HEAD").stdout.strip())
        return tmp, shas, env

    def _run(self, tmp, env, rev):
        return subprocess.run([sys.executable, str(SCRIPT), "--range", rev], cwd=tmp, env=env,
                              capture_output=True, text=True)

    def test_a_push_is_judged_alone_when_the_history_behind_it_is_an_agent(self):
        """The regression: one allowed commit on top of an agent commit used to fail."""
        tmp, shas, env = self._repo(["agent@instinct.com", "yhsn50505@gmail.com"])
        result = self._run(tmp, env, "%s..%s" % (shas[0], shas[1]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ok:", result.stdout)

    def test_it_still_fires_on_the_agent_commit_inside_the_push(self):
        """The smallest case it must catch, through the range the workflow actually passes."""
        tmp, shas, env = self._repo(["yhsn50505@gmail.com", "agent@instinct.com"])
        result = self._run(tmp, env, "%s..%s" % (shas[0], shas[1]))
        self.assertEqual(result.returncode, 1)
        self.assertIn("agent@instinct.com", result.stdout)

    def test_a_single_commit_range_reads_that_commit_only(self):
        """The first push to a branch passes one commit; the agent commit behind it is not judged."""
        tmp, shas, env = self._repo(["agent@instinct.com", "yhsn50505@gmail.com"])
        result = self._run(tmp, env, shas[1])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
