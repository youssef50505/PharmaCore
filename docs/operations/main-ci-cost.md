# What the CI suite costs per merge

Measured on 2026-12-05 from 00:00Z to 19:57Z (21:57 Cairo) on this repository, which is public.

## The numbers

| Measure | Value |
| --- | --- |
| CI runs created | 509 |
| CI runs on `main` (one per merged commit) | 164, of them 125 green |
| CI runs on PR branches | 345 |
| Runs cancelled | 121 |
| Jobs per run | 11 |
| Job-minutes for one green `main` run | 55.8 on average |
| Wall clock for one green `main` run | 44.5 minutes on average, mostly queue wait today |
| Estimated CI spend for the day | about 28,400 job-minutes (473 job-hours) |
| Share spent on `main` | about 9,150 job-minutes, 32% |
| CodeQL runs created | 500 |

`main` took 164 merges in 20 hours, so it queued a full 11-job suite every 7 minutes.

## Where one merge's 55.8 minutes go

Averages over the 28 green `main` runs that were sampled with per-job timings.

| Job | Minutes | Share |
| --- | --- | --- |
| backend (py3.12) | 15.5 | 28% |
| postgres-smoke | 14.2 | 25% |
| backend (py3.13) | 13.5 | 24% |
| e2e | 6.2 | 11% |
| frontend-tests | 2.2 | 4% |
| desktop-resilience | 2.0 | 4% |
| compose-smoke | 1.1 | 2% |
| dependency-audit | 0.4 | 1% |
| desktop | 0.3 | 1% |
| frontend | 0.3 | 1% |
| secret-scan | 0.1 | 0% |

Three jobs, the two backend versions and `postgres-smoke`, are 77% of every merge's cost.

## What running the suite on `main` actually buys

PR checks attach to the pull request's head sha, the last commit on the branch. A squash merge
creates a new commit on `main` whose tree is the pull request's changes applied to whatever `main`
was at merge time. Nothing has run on that commit. When `main` has moved since the pull request
was last updated, and today it moved 164 times, the tree that lands is a combination that has never
been tested as a whole.

So the pinned green reading on a pull request does **not** cover the merged commit. It covers the
pull request's head only. What `main`-only CI buys is the interaction between two changes that were
each green on their own, plus the few things that only mean something on `main` (`secret-scan` over
the real history, `pages build`). That is the whole justification for the 32% of the day it spends.

## Options

**A. Leave it.** 55.8 job-minutes per merge, about 9,150 job-minutes a day at today's rate. Every
merge costs a full suite, and the queue backs up whenever more than about four merges land within
one suite duration.

**B. Full matrix on pull requests, smoke suite on `main`.** `main` runs `secret-scan`,
`dependency-audit`, `postgres-smoke`, `e2e`, `compose-smoke`, `desktop-resilience`: 24.0
job-minutes per merge, 57% less, about 5,200 job-minutes saved a day. What is lost: the backend
unit suites and the frontend tests stop running on the merged tree. A base-drift break inside
backend unit tests would be found by the next pull request that touches that code, not at merge.

**C. One Python version on `main`.** `main` runs `backend (py3.12)`, `postgres-smoke`, `e2e`,
`secret-scan`: 36.0 job-minutes per merge, 35% less. Keeps the Python suite on the merged tree,
drops the py3.13 leg and the small jobs from `main`.

**D. Merge queue, then a smoke suite on `main`.** This repository is public, so GitHub's merge
queue is available at no cost. Pull requests enter the queue, the queue builds the merge commit on
the current base and runs the full suite against it, and only that commit merges. The landed sha
then has a green reading, which is the only arrangement where it does. `main` can drop to
`postgres-smoke`, `e2e`, `secret-scan`: 20.5 job-minutes, 63% less. The cost is serialisation: a
merge waits for a full suite, so throughput becomes roughly one merge per suite duration per queue
rather than 164 a day. Today's merge rate is not compatible with a merge queue unless the suite
gets shorter first.

## Where the pool pressure really comes from

`main` is 32% of the day. The other 68% is 345 CI runs on PR branches and 500 CodeQL runs, all
triggered by pushes to pull request branches. PR CI already cancels the run a new push supersedes,
so the remaining volume is the number of pushes times the size of the suite. Any real reduction in
queue pressure has to touch PR-push volume or CodeQL scope; shortening the `main` suite alone
removes at most a third.

## Decision, and its reversal an hour later

First adopted on 2026-12-05: the full matrix on pull requests, and a push to `main` running only the
smoke set (`secret-scan`, `migration-head`, `dependency-audit`, `postgres-smoke`, `e2e`, `compose-smoke`,
`desktop-resilience`, about 24.4 job-minutes), with a nightly full matrix on `main` to catch base drift.

Reversed the same night, deliberately. The smoke set skipped `backend`, `frontend`, `frontend-tests` and
`desktop` on a push to `main`, and those four are the required status checks. Two consequences, and the
second is the one that decides it:

1. A merge-path run reported those four as `completed skipped`, so `main` could read green while the
   backend and frontend tests had not run.
2. A job-level `if:` is evaluated before the matrix expands. The backend job therefore never expanded:
   it reported one skipped check under its literal, unexpanded name `backend (py${{ matrix.python }})`,
   and the required context `backend (py3.12)` did not exist on that commit at all.

A merge gate that asks whether `main`'s head has a green CI run is worth nothing if the head can be green
with its required checks absent. The smoke set came off the merge path, the full matrix runs on every
push to `main` again, and Actions minutes are free on a public repository, so the price is queue time.
That is the correct price for a `main` whose green means something.

What stayed, because it adds detection instead of replacing it: the nightly full matrix at 00:00 UTC with
its `ci-nightly` issue, the `migration-head` job, and the CodeQL narrowing (CodeQL is not a required
check, so a skipped scan there costs no reading).

## Next step: merge queue

This repository is public, so GitHub's merge queue is free. A pull request enters the queue, the
queue builds the merge commit on the current base, runs the full suite against it, and merges
exactly the commit that was tested. That is the only arrangement where the sha that lands has a
green reading, and it would let `main` drop to `postgres-smoke`, `e2e` and `secret-scan`
(20.5 job-minutes) with nothing lost.

The cost is throughput: a merge waits for a full suite, so the queue delivers about one merge per
suite duration rather than 164 a day. Revisit when the merge rate is not the thing being fought.

Not recommended at any point: `cancel-in-progress` on `main` pushes. `ci.yml` records the incident
that keying `main` by ref caused, where a queued run was cancelled with zero jobs and a merged
commit ended up with no checks at all.

## Update: the merge path is sharded across runners (measured, 2026-12-06)

The 20.5-minute run was not slow because of the amount of work. It was slow because one pytest process
uses one core, and the two slowest jobs each packed several pytest streams into a single four-core
runner: `postgres-smoke` ran the suite in three thirds plus the alembic drill plus the API smoke and
POS soak, all at once, and `backend` ran the suite in two halves per Python version. Streams inside a
job compete for the same cores; the job's wall time is their sum, not their slowest.

Measured before and after on the same suite, with nothing removed:

| | before (b0f8516b) | after (2186062b) |
| --- | --- | --- |
| run wall | 20.5 min | 9.5 min |
| job instances | 13 | 29 |
| job-minutes per run | 58.0 | 104.1 |
| slowest job | postgres-smoke, 1231s | backend tests (py3.13 shard 3/3), 560s |

Every test still runs: the shards are a partition of `tests/test_*.py`. The required check names did
not change: `backend (py3.12)` and `backend (py3.13)` are now fan-in jobs that `needs` their shards and
do nothing else, so a failing shard leaves the required check skipped rather than green (observed on
run 47583479045: one shard red, `backend (py3.12)` skipped, `backend (py3.13)` green).

So the price of the green `main` described above is roughly double the job-minutes (free on a public
repository) in exchange for half the wall time. That is the trade to keep in mind for the merge-queue
step: with the suite at 9.5 minutes, a queue that delivers one merge per suite duration is twice the
throughput it looked like at 20.5.

Further halving is available and parked: a balanced 6/4/5 split (`wip/balanced-shards`, fa507312) takes
the run to about 7 minutes. It is parked because it exposed a pre-existing order dependence in the
suite, filed as issue #1347: conftest binds one engine per pytest process, so every module in a process
shares one database, and `tests/test_supplier_lookup_indexes.py::test_indexes_exist` came back with a
table and none of its indexes under a different neighbour set. The fix belongs with that test, not with
the CI shape.
