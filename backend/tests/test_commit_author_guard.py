"""The guard that keeps agent and bot identities off main.

557 commits on main carry an author email that resolves to no GitHub account, so they count for nobody. The
rule is in AGENTS.md; the guard is backend/scripts/check_commit_authors.py, run on every push to main. These
cases are what it must do: fire on the identity it exists to catch, and stay silent on the three developers
who are allowed to push.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scripts.check_commit_authors import ALLOWED, offenders  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
