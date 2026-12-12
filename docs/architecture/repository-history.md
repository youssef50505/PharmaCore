# The re-root, and why an old branch cannot be rebased

On 28 November 2026, `563f3aab` ("chore(repo): reorganize architecture and file structure") was committed **with no
parent**. It is a new root: the tree is the same project, the history under it is not. Everything merged before it
lives in a line that this repository no longer descends from.

The practical consequences, all of them measured on 12 December while working through the pull request queue:

- **A branch created before the re-root shares no commit with `main`.** `git merge-base` returns nothing; `git rebase
  main` fails on the first commit; `git log --oneline main..branch` prints the entire history of both sides. A rebase is
  not "hard" on those branches - it is impossible.
- **The rebuild is a diff, not a rebase.** `gh pr diff <n> > /tmp/<n>.patch`, then a fresh branch off `origin/main`,
  `git apply --3way`, the touched tests, a commit, and a force-push to the PR's own branch. Every PR in that queue was
  rebuilt this way; several needed a conflict resolved by hand in the one file the re-root had rewritten.
- **A route or a line can look "lost" after the re-root and not be.** `docs/route-inventory.md` has the method that
  answers this with the app's own route table rather than with a regex: 190 routes before, 318 after, none missing.
- **The pre-re-root line's tip does not import.** `1c7e6d02` raises `NameError: MAX_LIMIT`; `62b4db36`, one commit
  earlier, is the newest pre-re-root commit that runs. Use that when comparing against "before".
- **A commit that starts a history has no checks of its own.** `563f3aab` was pushed with zero check runs, and main
  could not start until `04bd0053c` (2h32m later) put the import back. `main` now requires the five core checks for
  every update, admins included; the emergency path is an explicit, logged disable of the rule, never a silent bypass.

`backend/tests/test_app_imports_without_a_database.py` is the guard that would have caught that: it imports the app in
a clean interpreter with no database and fails in about a second.
