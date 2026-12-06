# Production configuration checklist

Set `PHARMACORE_STRICT_CONFIG=1` and the server refuses to start (before it touches the database)
unless all of this is true. It is off by default so an update never stops an existing deployment from
booting; switch it on once the checklist is met. Without it the same problems are only logged as warnings
where a warning already existed.

| Check | Setting |
| --- | --- |
| Fixed JWT signing key, 32+ random characters, not a placeholder | `PHARMACORE_SECRET_KEY` |
| No demo accounts (they have known passwords) | `PHARMACORE_DEMO_DATA=0` |
| Owner password, if set by env, is 10+ characters and not a known default | `PHARMACORE_ADMIN_PASSWORD` |
| No DEBUG logging | `PHARMACORE_LOG_LEVEL=INFO` |

Also set (warnings, not blockers): `DATABASE_URL` on PostgreSQL, real https `PHARMACORE_CORS_ORIGINS`,
`PHARMACORE_BACKUP_KEY`.

Without `PHARMACORE_SECRET_KEY` the server makes a random key and keeps it in the data folder
(`.secret_key`, mode 600). That is fine for one server, but it is lost on a read-only host and not shared
between hosts, so set the variable in production.

Run `python backend/scripts/go_live_check.py` for a PASS/FAIL report of this list and more (docs/go-live-readiness.md).

## Review notes (Nov 2026)

* `pip-audit` (resolved environment, 3.11): no known vulnerabilities. `npm audit --omit=dev`: 0 vulnerabilities.
* No secrets in tracked source. The only passwords in the repo are the demo accounts in `seed.py` (seeded only
  while `PHARMACORE_DEMO_DATA=1`, which is opt-in) and the e2e tests that log in with them.
* `docker-compose.yml` already requires `POSTGRES_PASSWORD` and `PHARMACORE_SECRET_KEY` and defaults demo data off.
* `deploy/smoke.sh` falls back to `admin123` when no password is passed; that is only for a local demo run. Its
  write day creates a real supplier, medicine, customer, purchase order, sale and return in the database the stack
  points at, so a live pharmacy runs it with `SMOKE_WRITE_DAY=0`.
* `compose-smoke` is a required check and boots the stack with `PHARMACORE_STRICT_CONFIG=1`, runs the write day and
  then `safe_upgrade`, which has to report the database up to date.
* Outdated but not vulnerable (majors, not upgraded here): lucide-react 0.511 (1.x), recharts 2.15 (3.x),
  typescript 5.8. vite 8.4 and @vitejs/plugin-react 6.3 are the current majors after the frontend upgrade.
  The fastapi/starlette major upgrade sits in the closed draft PR #277, owner decision still pending.
