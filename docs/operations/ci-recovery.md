# CI recovery

## Symptom: every check fails in about 2 seconds with no steps

The job annotation says: "The job was not started because recent account payments have failed or your spending limit needs to be increased."
This is GitHub billing, not a code problem. No test ran, so a red check here says nothing about the code.

## Fix the cause (repo owner)

GitHub, Settings, Billing and plans: fix the payment method, or raise the Actions spending limit.
Public repos run free, so also check that the repo did not become private.

## Re-run once billing works

CI is one workflow (`.github/workflows/ci.yml`, name `CI`) with these jobs: `backend-312` (ruff lint, then the suite split four ways) and `backend-313` (the suite split three ways), each shard in its own job on Python 3.12 or 3.13, with the required name `backend (py3.12)` as a fan-in job that needs every py3.12 shard (the py3.13 shards report their own results; there is no py3.13 fan-in, because a job created only after its shards finish always enters at the back of the queue); `frontend` (tsc + build), `frontend-tests` (vitest), `desktop` (Electron tsc + build), `desktop-resilience` (packaged-sidecar drills), `e2e` (Playwright, uploads its report when it fails); the PostgreSQL half as three jobs against their own `postgres:16` services: `postgres-suite` (the whole suite split eight ways), `postgres-migration-drill` (fresh database, the bad-row refusal, and the v2.0.1 upgrade drill) and `postgres-api-soak` (`pg_smoke.py` plus the POS load test with a 10-terminal 2-minute soak); `compose-smoke` (builds the production docker-compose stack and runs `deploy/smoke.sh`), plus the `secret-scan` and `dependency-audit` gates. CodeQL runs as a separate workflow. CI runs on every pull request and on every push to `main`; a new push to a PR cancels the run it supersedes.

## A skipped check whose name still contains `${{ matrix.shard }}`

A PR run can list a skipped check named exactly `backend tests (py3.13 shard ${{ matrix.shard }}/3)`, template and
all. It is a display artifact, not a job that ran: the workflow skips those shards with a job-level `if:`, GitHub
evaluates that condition before it expands the matrix, and a job that is skipped at that point is rendered with
its unexpanded name.

What it means: the job did not run, by design, and nothing failed. A skipped check is not a failure and does not
block a merge. What decides the merge is the four required names, `frontend`, `frontend-tests`, `desktop` and
`backend (py3.12)`, and a skipped required name counts as missing, not as green. If you need to know whether the
backend suite actually ran on a head, read that run's job list (Actions, the run, the job names on the left), not
the check list on the PR.

1. Re-run the latest `main` run first (Actions, CI, newest run on branch `main`, "Re-run all jobs"). Fix anything red before merging more.
2. For each open PR: open the PR, Checks tab, "Re-run all jobs". Or push an empty commit to the branch (`git commit --allow-empty -m "ci: retrigger"`), never force-push.
3. With the API (token with repo scope): `POST /repos/{owner}/{repo}/actions/runs/{run_id}/rerun`. Find the run id with `GET /repos/{owner}/{repo}/actions/runs?branch={branch}&per_page=1`.
4. Merge only when every job is green.

## PRs merged while CI was blocked

These were merged on local results (backend per-file, tsc, vitest, build, `CI=true` e2e). Their PR has a comment with the local results.
After billing is fixed, re-run CI on the newest `main` run and treat any red job as a regression from that window.

## Run the same checks locally

- Backend: `cd backend && for f in tests/test_*.py; do python -m pytest "$f" -q || exit 1; done` (one process per file; each uses its own temporary database). Install `requirements-dev.txt` first.
- Lint: `pip install ruff==0.14.4 && ruff check .` from the repo root (the rules are selected in `pyproject.toml`).
- Frontend: `cd frontend && npx tsc --noEmit && npm run test && npm run build`.
- E2E: `cd frontend && CI=true npx playwright test` (starts the API and the Vite server itself; delete `/tmp/pharmacore-e2e.db` first for a clean database).
- Do not commit `frontend/tsconfig.tsbuildinfo` changes from local builds.
