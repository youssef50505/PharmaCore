"""Every commit an agent pushes is authored by one of the three developers.

A commit whose author email belongs to no GitHub account (agent@instinct.com, worker@marssentinel.local, the
bot addresses) still lands on main, but it resolves to nobody: it never appears on the owner's contribution
graph and never counts for the person who did the work. 557 commits on main were authored that way before this
guard existed. The rule lives in AGENTS.md; this is the thing that fails when the rule is broken.

Run by .github/workflows/main-validation.yml on every push to main, over the commits that push added. The
history is not rewritten and old commits are not judged: the range is what the push introduced.
"""
from __future__ import annotations

import argparse
import subprocess
import sys

# The three developers on PharmaCore: the owner (both of his addresses) and the two teammates.
ALLOWED = frozenset({
    "yhsn50505@gmail.com",
    "youssef50505@users.noreply.github.com",
    "127223595+kerolosmichelle@users.noreply.github.com",
    "kerolosmichelle171@gmail.com",
    "196865561+youssef1-m@users.noreply.github.com",
})


def offenders(emails):
    """Author emails outside the allowed set: stripped, lowercased, deduplicated, sorted."""
    return sorted({e.strip().lower() for e in emails if e and e.strip()} - ALLOWED)


def _git_log(fmt, rev):
    """The commits named by `rev`: a range stays one argument, a single commit is read once.

    `A..B` is one revision argument to git. Splitting it into `A` and `B` asks git for the union of both
    histories instead, which is every commit on main: the guard then judges the 557 old agent commits it
    was written to leave alone, and fails on every push.
    """
    args = ["git", "log", "--format=" + fmt]
    if ".." in rev:
        args.append(rev)
    else:
        args.extend(["-1", rev])
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.splitlines()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fail when a commit's author email is not one of the three developers'.")
    ap.add_argument("--range", required=True, help="<before>..<after> for a push, or a single commit")
    args = ap.parse_args(argv)

    bad = offenders(_git_log("%ae", args.range))
    if bad:
        print("author emails outside the allowed set in %s:" % args.range)
        for email in bad:
            print("  " + email)
        print("\ncommits:")
        for line in _git_log("  %h %ae %s", args.range)[:20]:
            print(line)
        print("\nThe rule is in AGENTS.md: author every commit you push as Youssef Hassan <yhsn50505@gmail.com>.")
        return 1
    print("ok: every author email in %s belongs to one of the three developers" % args.range)
    return 0


if __name__ == "__main__":
    sys.exit(main())
