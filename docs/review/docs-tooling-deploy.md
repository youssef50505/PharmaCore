# Review: docs, tooling, CI and deploy files

Slice: every documentation file in `docs/`, `README.md`, `CONTRIBUTING.md`, `.env.example`, `docker-compose.yml`, both
Dockerfiles, `deploy/`, `scripts/`, `.github/` (workflow, templates, CODEOWNERS), `start.bat`, `pyproject.toml`,
`.editorconfig`, `.gitignore`.

Reviewed line by line on 2026-11-27, in parallel with the other lanes (this slice touches no feature code).

Method beyond reading: `ruff check .` (0.14.4, the rules in `pyproject.toml`), the full backend suite one process per
file (`153 files, 0 failures`), `tests/test_deploy_files.py` and `tests/test_deploy_client_ip.py` extended and green,
`tsc --noEmit`, `vitest run` (196 passed), `npm run build`, `scripts/check-bundle-budget.mjs` (entry 92.8 KB, heaviest
97.5 KB, total 340.6 KB), `python -m py_compile backend/scripts/*.py`, `node --check scripts/check-bundle-budget.mjs`,
`bash -n` on every shell script, an env-var extraction (every `getenv`/`environ` name in `backend/` diffed against
`.env.example` and `docs/env-vars.md`), and a check that every image and file a doc links to exists.

| File | Reviewed | Findings | Result |
|---|---|---|---|
| `.github/workflows/ci.yml` | yes | `postgres-smoke` installed only `backend/requirements.txt` (no `pytest`) and then ran `python -m pytest tests -q`, so the job could not start. `ruff` is configured in `pyproject.toml` and never ran. No `timeout-minutes` on any job, no `permissions`, no `concurrency` (superseded PR runs kept going), and a failed e2e left no report behind. | Fixed (#473): every pytest job installs `requirements-dev.txt`, pinned ruff gate, per-job timeouts, read-only token, PR concurrency cancel, Playwright report uploaded on failure |
| `pyproject.toml` | yes | `target-version = "py310"` while the runtime is 3.11 (`python:3.11-slim`, CI `3.11`). The lint config itself is correct and the repo is green on it. | Fixed (#473): `py311` |
| `README.md` | yes | `PHARMACORE_ADMIN_PASSWORD` said an empty value prints a random owner password in the log; `seed.py` leaves the database empty for the first-run setup wizard instead, so an operator would wait for a password that never appears. Also `test:e2e` said the API and UI must already be running, but `playwright.config.ts` starts both itself (#481). Money note still said amounts are floats "being migrated" (columns are `Numeric(14,2)`/`(14,4)` since 0011/0012). Two overlapping `Documentation` sections. The local test loop ended with `\|\| break`, which exits 0 on a failing file. "Node.js 20+" is under Vite 8's floor (`^20.19.0 \|\| >=22.12.0`). Seven role names presented as roles; four are stored and three are aliases. | Fixed (#474) |
| `CONTRIBUTING.md` | yes | Same `\|\| break` in the documented check. The money rule still described the pre-Numeric model. The PR template it points at exists. | Fixed (#474) |
| `docs/TESTING.md` | yes | The numbered gate list was cut in half by the `### Bundle size budget` heading, so gates 4 and 5 rendered as a new list. Install line said `requirements.txt` + `pytest` instead of `requirements-dev.txt`. "`CI=true` disables retries masking" is the opposite of `playwright.config.ts` (CI turns one retry on and stops server reuse). Bundle numbers were stale. | Fixed (#474) |
| `docs/ci-recovery.md` | yes | "four jobs" (there are five: `postgres-smoke` was missing) and "all four green". Same `\|\| break`. Typecheck command did not match CI. | Fixed (#474) |
| `docs/setup-local.md` | yes | `npm install` where every other doc says `npm ci`, Node floor, same `\|\| break`, CI description predates the Postgres job. Demo-account table matches `backend/app/seed.py` (7 users, 4 stored roles). | Fixed (#474) |
| `docs/deployment-docker.md` | yes | The compose walkthrough repeated the same wrong owner-password claim as the README (fixed in #493). The `safe_upgrade` instructions appeared twice (two headings, same content). The verification-status line claimed PG 14 verification only while the stack runs PG 16. | Fixed (#474): one section, status line states what was verified (PG 14 API; models, migrations and queries re-checked on local PG 16; images never built); HSTS note added in #476 |
| `docs/first-run-checklist.md` | yes | Its header rule ("the API sets nosniff / DENY / same-origin, do not repeat them in the proxy with different values") was violated by the shipped `nginx.conf` - see below. | Fixed (#476): guidance now says what the shipped config does |
| `docs/production-checklist.md` | yes | "Outdated majors" list still named vite 6.4 and @vitejs/plugin-react 4.7 (now 8.4 / 6.3) and pointed at draft PR #277, which is closed. | Fixed (#474) |
| `docs/migrations.md` | yes | The 0011 section read as current state although 0012 converted the rest. The text asserted an owner approval for the conversion that is not recorded in this repository. | Fixed (#474): 0012 noted; the approval claim removed (the migrations are merged facts, the record is not in the repo) |
| `docs/production-readiness.md` | yes | P0-5 (Postgres in CI) said "no job" although `postgres-smoke` exists; P0-7's job list had four; P0-8 and the "خطة Float إلى Numeric" section still read as a pending plan with an owner-approval claim; the plan's step 4 (`asdecimal=True`) is not what shipped (`asdecimal=False`). | Fixed (#478) |
| `docs/repo-review.md` | yes | Summary and finding 4 still said money is `Float` and needs owner approval. Branch-protection item listed four jobs. | Fixed (#478) |
| `docs/repo-completeness-audit.md` | yes | Fresh-clone test loop ended with `\|\| break`. Node note quoted the old README line. | Fixed (#478) |
| `docs/api-overview.md` | yes | 23 of the 138 routes in `app.openapi()` had no entry (advances, cash-out reject/list/cancel, customer/driver update, expense update/delete, exports, notifications, backup create/download/dry-run, session unlock, supplier credit notes). | Fixed (#486): each row's permission read from the route dependency; the diff now reports zero undocumented routes |
| `docs/payroll-month-lock.md` | yes | Documented `GET /api/payroll/payslip` (singular); the only route is `/api/payroll/payslips`. | Fixed (#481) |
| `docs/architecture.md` | yes | The `routers/` tree listed five modules and the CI line said "backend tests + frontend build" (five jobs now). | Fixed (#490); refreshed to 26 modules / 157 routes after `admin.py` was split (#512) |
| `docs/roles-and-permissions.md` | yes | Page matrix was missing `advances` and `rota`, which `ROLE_PAGES` gives to admin. Capability list and `role_view` behaviour matched the code exactly. | Fixed (#497) |
| `docs/teammate-handoff.md` | yes | `go_live.py:open_blockers()` turns this file's headings into the owner-facing "open blockers" list, and item 9 (medicines unpaginated) is fixed in the code, so every go-live run showed a resolved risk. Item 17 bundled a fixed half with an open one. | Fixed (#496): `open_blockers()` now returns 20 items, the remaining pagination gaps are real |
| `docs/security-production.md` | yes | Verified against the code: PBKDF2-SHA256 600k with 120k legacy rehash, 12h JWT, `.secret_key` created 0600, 15-minute throttle forget window, revoked-token denylist, diagnostics redaction. Its owner-password paragraph was the only correct one in the repo - see the README row. | Clean |
| `docs/timezone.md` | yes | After #484 there is no `date.today()` / `datetime.now()` / `utcnow()` left in `backend/app` outside `clock.py`, and an invalid `PHARMACORE_TZ` raises a named error, exactly as the doc says. | Clean |
| `docs/data-export.md` | yes | `data_export.py` matches: `REPEATABLE READ`, `password_hash`/`pin_hash` blanked, `login_throttle` and `revoked_tokens` skipped, `README.txt` in the zip. | Clean |
| `docs/restore-drill.md` | yes | `--keep`, `PG_BIN`, `DRILL_LOGIN` and the exit-code contract all exist in `pg_restore_drill.py`. | Clean |
| `docs/system-health.md` | yes | Thresholds match `frontend/src/components/SystemHealthPanel.tsx`: warn past 48h, bad past 7 days, warn at 20 failed logins, warn on any server error. | Clean |
| `docs/go-live-readiness.md` | yes | Flags `--json` / `--run-drill` / `--run-verify` exist, the six first-day steps match `go_live.py:first_day_checklist` in order, and the blockers list really is read from `teammate-handoff.md`. | Clean |
| `docs/diagnostics-bundle.md` | yes | `RECENT_ERRORS = 20` matches the "last 20 server errors" claim; the redacted-variable list matches `diagnostics.py`. | Clean |
| `docs/env-vars.md` | yes | The `PHARMACORE_ADMIN_PASSWORD` row carried the same wrong "random password in the log" behaviour (#493). Otherwise no variable the backend reads is missing from it, and no documented variable is unused. Pool variables are listed by a shared prefix rather than repeated in full - readable, left. | Clean |
| `docs/deployment-vercel.md` | yes | The files it names (`frontend/vercel.json`, `backend/index.py`) exist; the blocked-deploy explanation matches the symptom. | Clean |
| `docs/owner-quick-start.md` | yes | All 6 screenshot links resolve; steps match the shipped screens. | Clean |
| `frontend/nginx.conf` | yes | Server-level `X-Frame-Options: SAMEORIGIN` and `Referrer-Policy: strict-origin-when-cross-origin` also hit proxied `/api/` responses, which already carry `DENY` / `same-origin` from `main.py`: two conflicting values per response. `location /assets/` sets its own `add_header Cache-Control`, and nginx drops the inherited list, so hashed JS/CSS went out with no `nosniff`, no `X-Frame-Options`, no referrer policy. | Fixed (#476): headers on the two static locations only, with the API's values, repeated in both |
| `deploy/Caddyfile` | yes | The https profile terminates TLS and sent no HSTS, although the first-run checklist asks for it. `/api/*` routing, body limit and XFF behaviour are covered by `test_deploy_client_ip.py`. | Fixed (#476): `max-age=31536000` (no `includeSubDomains`, which would lock out a plain-HTTP subdomain) |
| `deploy/smoke.sh` | yes | Steps are ordered correctly, `set -euo pipefail`, `fail()` exits, wrong-password check is real, admin username matches `seed.py`. Hard-coded `/tmp/pc_smoke_*` paths - left (no behaviour risk). | Clean |
| `scripts/verify.sh` | yes | Every gate was a `bash -c` string with the repo path spliced in through nested quoting; the summary arrays were appended by hand in six places; `--skip-e2e` dropped the visual gate from the summary silently. | Refactored (#477), see below |
| `scripts/check-bundle-budget.mjs` | yes | Budget maths and exit codes correct (`entry?.[1].toFixed` short-circuits safely, gzip measured per chunk). Only the header comment numbers were stale. | Fixed (#474) |
| `scripts/erd.py` | yes | Generator is deterministic (sorted index rows, double run gives the same md5) and reads the live schema. Regenerated for 0012 in #456. | Clean |
| `docker-compose.yml` | yes | Healthchecks on `db` and `web`, the API's comes from the Dockerfile, `depends_on` conditions line up, named volumes for `pgdata`/`backups`/`appdata`, `stop_grace_period` covers a backup tick, `PHARMACORE_STRICT_CONFIG` defaults to 1. `POSTGRES_PASSWORD` is interpolated into `DATABASE_URL` unescaped - left, documented in `deployment-docker.md` (letters and digits only). | Clean |
| `backend/Dockerfile` | yes | pg client major pinned to the DB image and asserted by a test, non-root uid, `exec uvicorn` as PID 1, healthcheck uses the installed `curl`, no dev dependencies copied. | Clean |
| `frontend/Dockerfile` | yes | Multi-stage, `npm ci`, static output only, no build cache leak into the runtime image. | Clean |
| `.env.example` | yes | Every variable the backend reads appears here (or in `env-vars.md` for the test-only ones); the compose section matches `docker-compose.yml` defaults. The "empty is not unset" warning at the top is accurate for the app. | Clean |
| `start.bat` | yes | Starts both servers and opens the UI; no dependency check, so a first run without `npm ci` opens a window with an npm error. Left: it cannot be executed or verified from this environment (Windows only), and a blind edit to a `.bat` is riskier than the missing check. | Left |
| `.editorconfig` | yes | Python 4, JS/TS/JSON/YAML 2, `*.bat` CRLF. Consistent with the tree. | Clean |
| `.gitignore` | yes | Covers `data/`, `backups/`, `dist/`, `node_modules`, `*.db`, `.env*` (with `!.env.example`), `playwright-report/`, `*.tsbuildinfo`. One stale comment said the tsbuildinfo cache is "still tracked today". | Fixed: comment corrected in this PR |
| `.github/PULL_REQUEST_TEMPLATE.md`, `ISSUE_TEMPLATE/*`, `CODEOWNERS` | yes | The template exists (CONTRIBUTING points at it); CODEOWNERS is a single default owner, which matches a one-owner repo. | Clean |

## Left for a product decision

- **`engines` in `frontend/package.json`.** Nothing records the Node floor the build actually needs (Vite 8 wants
  `^20.19.0 || >=22.12.0`); the docs now say it, the machine does not enforce it. Adding `engines` would make `npm ci`
  fail loudly on an old Node - worth doing, but it is a `package.json` edit in the frontend lane's file while that lane
  is active, so it is reported instead of merged here.
- **`POSTGRES_PASSWORD` inside `DATABASE_URL`.** Compose interpolates the raw value into the connection string, so a
  password with `@`, `:` or `/` breaks the URL. The docs say to use letters and digits; a startup check would be
  better than a doc rule.
- **Visual regression baselines in CI.** `e2e` runs `e2e/visual.spec.ts`, whose baselines are environment-specific
  (`docs/TESTING.md` says so). They were generated on this Linux box; whether ubuntu-latest matches has never been
  observed because Actions is billing-blocked. Expect the first green run to need `--update-snapshots`.
- **GitHub Actions runs again, on `youssef50505/PharmaCore`.** The fork's runs failed every job with no steps (the
  billing signature); on the new repo the same workflow executes, so #473's changes are proven in practice: the pytest
  jobs install their dependencies and `postgres-smoke` now runs the full 891-test suite instead of failing before
  pytest starts. Main is still red, for reasons owned by other lanes: `postgres-smoke` (the pg_restore backup/restore
  cluster) and `frontend-tests` (`ReportsPage.cancel.test.tsx`, which also throws an unhandled
  `TypeError: Cannot read properties of undefined (reading 'length')` at `ReportsPage.tsx:263`).

## The e2e job, once CI actually ran (2026-11-27)

The first real run turned the e2e job into a list of findings rather than a green tick:

- **The visual baselines were never a rendering problem.** Regenerating them on the runner produced images identical to
  the committed ones for 17 of 18 pages. They failed because `visual.spec.ts` sorts last, so the screenshots compared
  the pages as seeded against a demo database that the earlier specs had already sold, refunded and corrected in.
  `playwright.config.ts` now has two projects (`visual`, `e2e`) and CI runs `--project=visual` first on a fresh database
  (#21). The hours page also needed its clock cells masked: the demo seed stamps every attendance row with
  `check_in=now`, so those cells change on every run.
- **`ci.yml` uploaded `playwright-report` on failure but no reporter wrote it**, so every red e2e run threw away the
  expected/actual/diff images. The reporter is now configured for CI; that artifact is what identified the real cause.
- **A real product bug:** the attendance correction dialog sent the `datetime-local` value through
  `new Date(value).toISOString()`, which parses it in the browser's timezone, so any device not set to Cairo saved a
  shifted time and a UTC browser could push it into the future (#19). The API already treats a naive datetime as
  app-local, so the fix is to send the value as typed.
- **A stale test, not a bug:** `features.spec.ts` still expected the retired `shift_manager` dashboard (#20). The role
  merge made that view unreachable; `dashboard_summary`'s `shift_manager` branches (`app/routers/core.py:235-240`),
  `_my_shift_dashboard` and `role_view === 'shift'` in `DashboardPage.tsx:372` are now dead code for the backend-core
  and frontend lanes to remove.

## Refactor (no behaviour change)

- `scripts/verify.sh` (#477): one named function per gate (`backend_sqlite`, `backend_postgres`, `frontend_tsc`,
  `frontend_vitest`, `frontend_build`, `bundle_budget`, `e2e_smoke`, `e2e_visual`) instead of eight `bash -c` strings
  with spliced paths; `gate()`/`skip()`/`record()` replace the hand-maintained summary arrays; `e2e <db> <specs...>`
  replaces the duplicated rm/run/rm sequence. Same gates, same order, same logs, same exit code.
- `.github/workflows/ci.yml` (#473): the two Python jobs shared the same install dance with different results; both now
  install one requirements file, and the job list reads top to bottom as lint+tests, typecheck+build, unit tests,
  e2e, Postgres.
- Tests added so the runner cannot rot: `tests/test_deploy_files.py` now runs the real `verify.sh` with stub
  `python`/`npx`/`npm`/`node` binaries and asserts `ALL GATES PASSED` + exit 0 when every gate passes and
  `SOME GATES FAILED` + exit 1 when one fails, parses every shell script with `bash -n`, and checks the workflow's
  install/timeout/lint invariants.

## Not in this slice (reported, not touched)

- `backend/scripts/*.py` (go_live_check, check_integrity, money_totals, pg_smoke, pg_restore_drill, perf_bench,
  perf_search, import_export_zip, shift_stored_times) and `backend/scripts/perf_seed.sql`: these are operator tools
  that exercise feature code owned by other lanes. They are parse-checked here (`py_compile`), their CLI contracts are
  read where CI or the docs call them (`pg_smoke.py` in `postgres-smoke`, `go_live_check.py` in
  `docs/go-live-readiness.md`, `money_totals.py` in `docs/migrations.md`), and their behaviour belongs to the lane that
  owns the feature they drive.
