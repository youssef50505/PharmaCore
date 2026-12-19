# Running the gates locally

These are the local gates a PR must pass before merging. Run them on the PR branch after merging current `main` into it. GitHub Actions is the gate that decides: the required checks have to be green on the head commit, so run these locally first rather than paying a round trip for a red check.

## Timestamps in tests: use the app clock, never the host clock

The database stores naive wall-clock time in the pharmacy's timezone, produced by `app.core.clock` (`Africa/Cairo`
by default, `PHARMACORE_TZ` overrides it). CI runners are UTC, so `datetime.now()` on the runner is two hours
behind what the app writes and every seeded or app-created row looks like it came from the future. A test that
bounds such timestamps must take its "now" from the same clock:

```python
from tests.support import app_now
assert row.created_at <= app_now()
```

This is not cosmetic: it is how a real observation ("a sale stamped 15:35 while the clock said 12:32") turned out
to be a timezone difference rather than data from the future.

## One command: scripts/verify.sh

```bash
./scripts/verify.sh
```

runs every gate below and prints a PASS/FAIL summary at the end (exit code 0 only when everything passed):

1. backend pytest on sqlite, one process for the whole suite
2. backend full suite on PostgreSQL, only when `PHARMACORE_TEST_PG` is set (see below)
3. frontend `tsc --noEmit`, `vitest run`, `npm run build`, bundle budget
4. smoke e2e (`e2e/smoke.spec.ts` English + `e2e/arabic.spec.ts` Arabic/RTL core owner flow + `e2e/a11y.spec.ts` real-keyboard dialog accessibility, fresh throwaway sqlite db, `CI=true`)
5. visual regression baselines (`e2e/visual.spec.ts`)

### Bundle size budget

Pages are code-split per route (`React.lazy` in App.tsx), so the entry chunk is what a login pays for and each page loads on demand. `scripts/check-bundle-budget.mjs` runs after the build in verify.sh and fails when any of these move past the budget (gzipped JS, ~15% headroom over the sizes when the budget was set):

- entry chunk: 110 KB
- largest chunk: 130 KB
- first load (index + vendor + shared + icons + runtime): 160 KB
- all JS combined: 415 KB. The first-run setup screens (`SetupWizard-*`) are **excluded from the total by name** and carry their own 25 KB cap, because they only exist before the first account does; if that chunk is missing from the build the check fails, so the exclusion cannot widen. A second exemption needs a written decision, not a line in the file. The history of every raise is in the comments of `scripts/check-bundle-budget.mjs`.

To change a threshold, edit the constants at the top of `scripts/check-bundle-budget.mjs` and justify the change in the PR.
### Visual regression baselines

`e2e/visual.spec.ts` snapshots the key owner pages (login, dashboard, shifts, hours/payroll, security) in Arabic RTL at mobile (390x844) and desktop (1280x800), committed under `frontend/e2e/visual.spec.ts-snapshots/`. Comparison tolerance: `maxDiffPixelRatio: 0.02`. Volatile regions are masked, not compared: the dashboard's seed-relative KPI amounts/percentages/chart, the security audit log table (every login appends a row), the hours month input, toast areas.

After an intentional UI change, regenerate and review the baselines:

```bash
cd frontend
rm -f /tmp/pharmacore-e2e.db
CI=true E2E_DATABASE_URL=sqlite:////tmp/pharmacore-e2e.db npx playwright test e2e/visual.spec.ts --update-snapshots
git diff --stat e2e/visual.spec.ts-snapshots   # review what changed before committing
```

Baselines are environment-specific (system fonts shape the pixels): regenerate them if the test runner moves to a different machine or OS, and expect CI (ubuntu-latest) to need its own set the first time Actions runs again.

Useful options:

```bash
./scripts/verify.sh --skip-e2e            # skip the Playwright gate
PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_suite \
  ./scripts/verify.sh                     # also run the full suite on Postgres
```

Per-gate logs land in a `verify-logs.*` directory under /tmp, printed at the end on failure. Paste the summary block into the PR before merging.

The sections below describe each gate in detail and how to run it by hand.

## Backend (pytest)

The whole suite runs in one process, the same command CI uses. `backend/tests/conftest.py` makes that safe: the first import binds one throwaway SQLite database (never `backend/data/pharmacore.db`), and before every test module it resets the backup folder, the DB-backed login throttle and the export rate limiter. A module that needs its own folder declares `TEST_BACKUP_DIR`; a module that needs its own database builds a private engine (see `test_migrations.py`).

```bash
cd backend
pip install -r requirements-dev.txt   # requirements.txt + pytest + httpx
python -m pytest tests -q             # ~6 minutes on one CPU
python -m pytest tests/test_x.py -q   # one file while developing
```

### A sandbox whose package index is older than `requirements.txt`

A container or offline machine sometimes has a Python package index that carries none of the newest pins:
no `fastapi 0.165.0`, no `sqlalchemy 2.1.9`, no `pillow 13.0.0`. `pip install -r requirements-dev.txt` then
fails on the whole file, and every session spends twenty minutes discovering the same seven packages.

`backend/requirements-sandbox.txt` is the set such an index can actually produce, with each divergence from
`requirements.txt` written down next to the version. One command installs it into its own virtualenv and runs
the tests from it:

```bash
./scripts/verify-sandbox.sh --install                 # create backend/.sandbox-venv and install
./scripts/verify-sandbox.sh                           # whole backend suite in that venv
./scripts/verify-sandbox.sh tests/test_health.py -q   # one file; args go straight to pytest
./scripts/verify-sandbox.sh tests -q -k attendance    # a keyword slice
```

It prints the library versions it runs with, because the numbers mean nothing without them.

**A green sandbox run is a weaker claim than CI's.** Different library versions, no PostgreSQL, no
Playwright, no Electron. Write it as `sandbox: 124 passed, 0 skipped`, never as "the suite passes". The
required checks on the pull request are still the gate.

What the sandbox costs, measured on a two-core 1 GB container on 2026-12-19: installing the set takes about
15 s, the suite collects 5,806 tests in 7 s, and the whole suite is roughly 22 minutes there rather than the
six minutes one CPU takes on a normal machine. That is why a session runs a file or a keyword slice and
leaves the full suite to CI.

If a file passes alone but fails in the full run, it leaked state or relied on another file's data: fix the file (give it its own engine or reset in `conftest.py`), do not go back to one process per file.

## Frontend (typecheck, unit tests, build)

```bash
cd frontend
npm ci
npx tsc --noEmit        # typecheck
npx vitest run          # unit tests
npm run build           # production build
```

## End-to-end (Playwright)

The Playwright config boots its own backend (port 8000) and frontend (port 5173). `CI=true` is what CI sets: it allows one retry and stops Playwright from reusing an already running server, so you test what CI tests.

```bash
cd frontend
CI=true E2E_DATABASE_URL=sqlite:////tmp/pharmacore-e2e.db npx playwright test
# delete /tmp/pharmacore-e2e.db first if it exists
```

### One database per spec file

One backend serves the whole run, so the database is shared unless something makes it per-spec. `e2e/fixtures.ts` does: before the first test of every spec file it wipes the database and reseeds the demo dataset through the product's own Restore demo data (`POST /api/admin/reset-demo-data`), about a second per file. Tests inside one file still share their file's database, so a spec that walks a flow across several tests is unaffected; a spec that sells stock or leaves a shift open no longer changes what the next file sees (#2333).

Specs import `test` and `expect` from `./fixtures`, not from `@playwright/test`, so the reset applies without asking. Two rules follow from it:

- A hook that writes settings must be `beforeEach`, not `beforeAll`: the reset runs with the first test of the file, after a `beforeAll` would have run, and it would wipe what that hook wrote (`shared-device.spec.ts`).
- The reset refuses to run against a database whose name does not say e2e, because it empties every table. Point `E2E_DATABASE_URL` at a throwaway file (the default is `sqlite:////tmp/pharmacore-e2e.db`); `E2E_ALLOW_DEMO_RESET=1` overrides the refusal for a demo database with another name. A reset that does not answer 2xx fails the spec with that sentence instead of letting it run on leftovers.

`e2e/db-isolation-a-empty-shelf.spec.ts` and `e2e/db-isolation-b-shift-open.spec.ts` are the regression pair: both assert the seeded shelf and an empty drawer, then dirty the database, so whichever runs second proves the other did not leak.

### When the config cannot boot its own servers

The config starts the backend with `python3 -m uvicorn`. If that `python3` is not the project venv, the run dies before
the first test with `No module named uvicorn`, which reads like a broken config rather than the wrong interpreter.
Start both servers yourself from the venv and Playwright reuses them (it only refuses to reuse under `CI=true`):

```bash
rm -f /tmp/pharmacore-e2e.db*          # see the next section
cd backend && source ~/venv/bin/activate   # or wherever the project venv lives
PHARMACORE_DEMO_DATA=1 DATABASE_URL=sqlite:////tmp/pharmacore-e2e.db \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 &
cd frontend && npm run dev &
# wait for http://127.0.0.1:8000/docs and http://127.0.0.1:5173 to answer, then
npx playwright test e2e/<spec>
```

### A leftover database from an older schema blocks startup

The app refuses to run against a schema older than the code, on purpose: a `/tmp/pharmacore-e2e.db` left behind by an
earlier branch stops the server with `SchemaOutOfDate` and names the missing columns (for example
`sale_items.sold_unit`, `sale_items.sold_quantity`, `sale_items.sold_unit_price`). Nothing is written to the database.
Delete the file and the app creates and seeds a fresh one; do not point `safe_upgrade` at a throwaway e2e database.

## PostgreSQL smoke (opt-in)

`tests/test_smoke_postgres.py` covers the main flows against a real Postgres: login, shift open, cash sale (FEFO), shift close, payroll month report, and a real `pg_dump` backup. It is skipped unless `PHARMACORE_TEST_PG` points at a scratch database (same convention as `tests/test_backup_postgres.py`):

```bash
cd backend
export PATH=<postgres bin dir>:$PATH          # pg_dump must match the server major version
createdb -h localhost -p 55432 -U postgres pharmacore_smoke
PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_smoke \
  python -m pytest tests/test_smoke_postgres.py -q
```

The database is dropped and recreated on every run; never point it at real data. Create the cluster with UTF8 encoding (`initdb -E UTF8 --locale=C.UTF-8`), otherwise seeding Arabic data fails.

## Whole backend suite on PostgreSQL (opt-in)

The same `PHARMACORE_TEST_PG` variable switches the ENTIRE suite to one shared scratch Postgres database. `tests/conftest.py` binds the SQLAlchemy engine before any test module import, so the per-file sqlite paths are ignored and sqlite stays the default when the variable is unset.

```bash
cd backend
createdb -h localhost -p 55432 -U postgres pharmacore_suite   # scratch only, never real data
PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_suite \
  python -m pytest tests/ -q
```

Notes:

- One-process only in this mode: all files share the database, so the conftest per-module isolation (backup dir reset, login-throttle clear) is what keeps files independent — same contract as a one-process sqlite run.
- Dialect differences this mode exists to catch: varchar length enforcement, case-sensitive `LIKE`, stricter type coercion, real foreign keys under concurrency.
- Known PG-only failures that belong to a feature lane are listed in `docs/teammate-handoff.md`, not fixed in test code.

## Continuous integration: the same jobs on a pull request and on main

`.github/workflows/ci.yml` runs all eleven of its jobs on a `pull_request` and on a `push` to `main`, so main
cannot be green on a smaller set than a PR. Only `codeql.yml`'s analyze jobs and `image-scan.yml` are deliberately
PR-only (main runs CodeQL on its own push workflow). Each push run is keyed by its commit in the concurrency group,
so a queued run is not cancelled by the next merge: a run that shows zero jobs, or a row of `cancelled` checks, was
cancelled, never green. A pull request keeps one live run per ref, so a rerun of an older attempt cancels the run for
the current head - the rule is no rerun of an older attempt once a newer push exists. If a merge does not show all
eleven, treat main as unverified until it does.
