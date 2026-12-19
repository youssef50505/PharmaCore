# DevOps map

One page that says where things are. Every line points to the file that holds the detail.

## What ships

The **Windows desktop app (Electron installer)** is the main product: a pharmacy installs one `.exe`, the engine and database run on that PC, and the app updates itself from the GitHub Release.
**Containers are not the main product.** The Docker files are for backend development, tests, and LAN or small-server setups (see `docs/deployment-docker.md`, `docs/operations/lan-multi-pos.md`). Do not read a container fix as a change a desktop pharmacy will see.

## Pipeline

| Stage | Where | What it does |
| --- | --- | --- |
| Pull request | `.github/workflows/ci.yml` | 14 checks: backend tests on Python 3.12 and 3.13, PostgreSQL smoke, frontend type check and tests, e2e with screenshot baselines, desktop tests and resilience drill, compose stack build + `deploy/smoke.sh`, dependency audit, secret scan. Merge only when all are green (squash, pinned to the head commit). `compose-smoke` is a required check and the only one that runs production mode: the stack boots with `PHARMACORE_STRICT_CONFIG=1`, `deploy/write_day.py` receives stock, sells, returns, reads and exports the closing and closes the drawer, then `safe_upgrade` has to report the database up to date. |
| Code scanning | `codeql.yml` | CodeQL on push, pull request and weekly. |
| Image scan | `image-scan.yml` | Trivy on the api and web images. HIGH or CRITICAL with a fix available fails the run. Separate from CI so a new advisory does not turn main red. |
| Nightly | `nightly.yml` | Long checks, and the ledger restore drill (see Backups). |
| Weekly | `db-resilience.yml` | PostgreSQL migration and restore drill. |
| Dependencies | by hand | No update bot: dependency and base-image bumps are raised by hand, one small PR through the same 14 checks. Dependabot was removed on 5 Dec 2026 (config file and the repo's security-update setting are gone). |
| Release | `auto-release.yml`, `desktop-release.yml` | A version-bump PR merges; when CI on that commit is green the installer is built, installed on a clean Windows runner (silent install, health check, first-run wizard, uninstall keeps data) and only then tagged and published, so a build that will not start leaves no tag behind. Steps in `docs/operations/desktop-release.md`, the ordering and why in `docs/operations/release-automation.md`. |
| SBOM | `image-sbom.yml` | After a release, a CycloneDX list of what is inside each image is attached to the release. |
| Container images | `ghcr-publish.yml` | After a release, the api and web images are built from the tag and pushed to GHCR as `ghcr.io/<owner>/<repo>/api` and `/web`, tagged with the release and `latest`. Pull with `docker pull`. |
| Staging | `staging.yml` | Every push to main: builds the compose stack, waits for `/api/health`, runs `deploy/smoke.sh`, keeps the logs as an artifact, tears it down. The path to a real staging host is one repository variable; see `docs/operations/staging.md`. |
| Coverage | `ci.yml` (backend job) | The backend job writes a coverage summary into the run's job summary and its log. Reported, never enforced: no threshold turns main red. |
| Identity guard | `main-validation.yml` | Every push to main: `backend/scripts/check_commit_authors.py` fails the push if a commit carries an author email outside the three developers' five addresses (see AGENTS.md). |
| Long soaks and drills | `soak.yml`, `desktop-soak.yml`, `perf-load.yml`, `tests-alone.yml`, `covmap.yml`, `poppler-probe.yml`, `stuck-run-watchdog.yml` | Scheduled/on-demand checks that are not part of the PR lane: long-running soak and load runs, every test file run alone, a coverage map, a PDF toolchain probe, and a watchdog for stuck workflow runs. |

## Environments

- **Desktop (production for most pharmacies):** SQLite on the pharmacy PC, engine on port 18420, data in the user's app-data folder.
- **LAN server:** one PC runs the server, other tills connect (`deploy/lan/`, `docs/operations/lan-multi-pos.md`).
- **Docker compose:** PostgreSQL 16 + API + nginx web, optional HTTPS with Caddy (`docker-compose.yml`, `deploy/Caddyfile`). Container logs are capped at 10 MB × 3 files per service, so a server left running for months cannot fill the disk the database writes to; `docker compose logs` still shows the recent past.
- **CI:** throwaway databases and the compose stack on GitHub runners. There is no shared staging server.
- **GitHub Environments:** `staging` (used by `staging.yml`) and `production` (reserved for the day a deploy step exists). Free on a public repository; protection rules live in the repository settings, not in the workflow files.

## Images

| Image | Source | Base (floating tag, bumped by hand: no update bot since 5 Dec 2026) |
| --- | --- | --- |
| api | `backend/Dockerfile` | `python:3.13-slim` plus the PostgreSQL 16 client (must match the database image major, checked by `tests/test_deploy_files.py`) |
| web | `frontend/Dockerfile` | `node:22-alpine` to build, `nginx:1.30-alpine` to serve |
| db | `docker-compose.yml` | `postgres:16-alpine` |
| caddy (https profile) | `docker-compose.yml` | `caddy:2-alpine` |

Images are built from source on the machine that runs compose. A release also publishes the api and web images to GHCR (`ghcr-publish.yml`), so a server can pull instead of building.

## Backups

- The app takes a snapshot every `backup_interval_hours` (default 24) and keeps the newest `backup_keep_last` (default 14). `PHARMACORE_BACKUP_KEY` encrypts them. A second folder copy is described in `docs/operations/offsite-backup.md`.
- A backup can be checked before a restore from the Security page.
- Restore drills: `docs/restore-drill.md`. Nightly in CI, a populated database is backed up, restored into a clean file and compared (row counts, sales, purchases, cash and every ledger account).

## Monitoring

What exists: `GET /api/health` (checks the database), the owner's System Health card on the Security page (`docs/operations/system-health.md`), an audit log with server errors and failed logins, an `X-Request-ID` on every response, JSON logs with `PHARMACORE_LOG_FORMAT`, and a diagnostics bundle for support (`docs/operations/diagnostics-bundle.md`).
What does not exist: an external uptime monitor or alert service. A desktop pharmacy is only seen by the owner looking at the app. Add one before running a hosted server for customers.

## Secrets

- Runtime settings are environment variables (`docs/env-vars.md`, `docs/production-checklist.md`). `PHARMACORE_STRICT_CONFIG=1` refuses a weak configuration at start.
- `.env` is never committed; compose refuses to start without `POSTGRES_PASSWORD` and `PHARMACORE_SECRET_KEY`.
- Repository secrets for signing the installer (SignPath) are not set yet, so installers are unsigned until they are. See the Code signing policy in the README.
- CI runs a secret scan on every pull request.

## Rollback

- **Desktop:** install the older version over the newer one; steps and limits in `docs/reinstall-old-version.md`. Migrations only move forward in general, so if a newer version changed the database, restore a snapshot taken before the upgrade (one is made before every upgrade).
- **Compose:** check out the older tag, rebuild, and restore the database snapshot if a migration ran (`docs/migrations.md` lists the rollback for each).
- **Release:** a bad release is superseded by the next patch version; the update feed (`latest.yml`) always points at the newest.
