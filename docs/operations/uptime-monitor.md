# Uptime monitor on `/api/health`

`GET /api/health` is the one address that answers "is this install actually working?" without a login. Point a free
external monitor at it and the owner hears about a dead server before a pharmacy calls.

## What the endpoint answers

| Situation | Status | Body |
| --- | --- | --- |
| Serving, database reachable | `200` | `{"status":"ok","database":"ok","system":"PharmaCore v2.0.6","mode":"pharmacy-management-v1"}` |
| Process up, database unreachable | `503` | `{"status":"degraded","database":"unreachable","system":"PharmaCore v2.0.6"}` |
| Nothing listening (container down, host down, network) | no answer | connection error or timeout |

The database check is a real `SELECT 1`, not a static 200, so a broken database cannot hide behind a healthy web
process.

## Setting the monitor up

Free, no third-party account inside this repository: the owner signs up for the monitor, and the URL is the only thing
that leaves the building.

1. Pick a monitor: UptimeRobot (free tier: 50 monitors, 5-minute checks), healthchecks.io, or Uptime Kuma on the same
   LAN if the install is not reachable from the internet.
2. Monitor type: **HTTP(s)**, method `GET`.
3. URL: `https://<the install's address>/api/health` — the public address of the server or LAN box. Use HTTPS; a plain
   HTTP health check over the internet only tells the world the install exists.
4. Interval 5 minutes, timeout 10 seconds, alert after **2** consecutive failures (one blip should not wake anyone).
5. Add a keyword check on the body: the text `"database":"ok"`. Then a `503` and a fake `200` both count as down.
6. Alert to the owner's email and phone.

Copy the resulting monitor URL and check name into the owner's records, so a future change to the address is one edit.

**A desktop install on a pharmacy PC is not monitorable this way** and should not be exposed to the internet. For those
the app's own health lives in the tray and in the log files (`docs/operations/diagnostics-bundle.md`), and the release
pipeline installs the app on a clean Windows runner on every release to prove it starts.

## When it fires

In this order, on the machine that runs the stack:

1. `curl -i http://localhost:8080/api/health` — a `503` means the API is up and the database is not; start with the
   `db` container. No answer at all means the API or the host is down.
2. `docker compose ps` — which container is not running.
3. `docker compose logs --tail 200 api db` — the first error is usually the cause.
4. `df -h` — a full disk shows up as `507` responses and failed writes before the health check notices.
5. `./deploy/smoke.sh http://localhost:8080 "$PHARMACORE_ADMIN_PASSWORD"` — the same checks a deploy runs.

Then `docs/operations/system-health.md` for what to look at inside the app, and `docs/production-checklist.md` before
declaring it healthy again. A restore, if it comes to that, is in `docs/restore-drill.md`.
