# What CodeQL costs, and what it would cost to narrow it

Measured on 2026-12-05 from 00:00Z to 19:57Z, same window as the CI measurement in
`main-ci-cost.md`.

## What runs today

`codeql.yml` has one job, `analyze`, with a two-language matrix: `python` and
`javascript-typescript`. It triggers on a push to `main`, on every pull request targeting `main`,
and on a weekly schedule (Monday 06:00 UTC). A new push to a PR cancels the run it supersedes; main
pushes and the weekly run always finish.

## The numbers

| Measure | Value |
| --- | --- |
| CodeQL runs created today | 501 |
| Runs on `main` (one per merged commit) | 164 |
| Runs on PR branches | 337 |
| Jobs per run | 2 |
| Minutes per `analyze (python)` job | 3.2 on average |
| Minutes per `analyze (javascript-typescript)` job | 3.0 on average |
| Job-minutes per run | about 6.2 |
| Estimated CodeQL spend for the day | about 3,100 job-minutes (52 job-hours) |

CodeQL is 11% of the day's CI minutes (28,400) but doubles the number of queue entries, which is
what makes it feel as heavy as CI: 501 runs against CI's 509.

## What the two languages actually see

A sample of the last 30 merged pull requests, by the paths they touched:

| Paths touched | Pull requests |
| --- | --- |
| backend only | 24 |
| docs only | 2 |
| frontend only | 2 |
| backend and frontend | 2 |
| desktop only | 0 |

So the JS/TS analysis had nothing new to look at in 26 of 30 pull requests, and the Python analysis
had nothing new to look at in 4 of 30. Each of those still paid its full scan of unchanged code.

## Options

**A. Leave it.** 501 runs and about 3,100 job-minutes a day, 328 of those runs scanning a tree that
was already scanned on the pull request that produced it.

**B. Drop the push-to-main trigger.** Keep pull requests and the Monday schedule. Saves 164 runs and
about 1,020 job-minutes a day, 33%. What is lost: the same-codebase rescan that happens when a merge
lands. Static analysis does not depend on the merge: the pull request already scanned those changes,
and the weekly run still scans all of `main`. The gap is that a problem created by combining two
pull requests is caught at the next Monday scan instead of the same night.

**C. Path-filter the two languages on pull requests.** Python analysis only when `backend/` changes,
JS/TS only when `frontend/` or `desktop/` changes, and skip both for docs-only changes. From the
sample that keeps the Python job on about 87% of pull requests and the JS/TS job on about 13%,
cutting roughly half of the PR-side minutes (about 1,030 a day) and, more usefully, halving the
number of jobs queued per pull request. What is lost: nothing that a changed path could have
introduced, because the language whose code did not change is not scanned.

**D. B and C together, plus one nightly CodeQL run on `main`.** Dropping the per-merge runs and the
unneeded language jobs takes CodeQL from about 3,100 to about 1,070 job-minutes a day, 66% less, and
from 501 runs to about 340. The single nightly run (about 6 job-minutes) keeps a daily reading of the
whole `main` tree, so the base-drift gap in B closes for 0.2% of today's spend.

## Recommendation

D. It is the only option that cuts the load without giving up a daily whole-tree reading, and the
nightly run can ride in the same slot as the nightly full CI matrix at 02:00 Cairo.

One caveat that belongs with the numbers: CodeQL's value here is not the minutes it costs, it is the
alerts it raises. Before narrowing the triggers, the alerts it has actually produced should be
counted, so the narrowing is judged against findings rather than only against load. That count is not
in this document yet.
