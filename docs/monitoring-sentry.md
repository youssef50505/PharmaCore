# Error reporting (Sentry), optional

The pharmacy PC runs everything locally: the Electron app, the Python engine and the database. When something breaks on a pharmacy PC, the only trace today is the log file on that PC, which nobody reads unless the pharmacy calls.

This page describes the optional crash reporting that can send those errors to a Sentry project so the owner can see them. **It is off by default.** With no DSN the engine does not even import the Sentry package, and nothing leaves the PC.

## Turning it on

1. Create a Sentry project (free tier is enough; Python platform) and copy its DSN, the `https://<key>@<host>/<project>` string.
2. Set the environment variable on the pharmacy PC (or in the server's environment for a Docker / LAN install):

   | Variable | Value | Meaning |
   | --- | --- | --- |
   | `PHARMACORE_SENTRY_DSN` | the DSN | Turns reporting on. Empty or missing = off. |
   | `PHARMACORE_SENTRY_ENVIRONMENT` | `production` (default) | Free label shown next to each event, e.g. `pilot` or the pharmacy name. |

   Windows desktop: set it as a **user** environment variable before starting PharmaCore:

   ```powershell
   [Environment]::SetEnvironmentVariable("PHARMACORE_SENTRY_DSN", "https://key@o0.ingest.sentry.io/1", "User")
   ```

   Then restart the app. To turn it off again, set the variable to an empty string (or delete it) and restart.
   Docker: add the line to the `.env` file used by `docker-compose.yml`.

3. Restart the engine. The log shows `error reporting to Sentry is ON` when it started, or a warning when the DSN was rejected. A bad DSN never stops the server.

## What is sent

Only crash reports. No performance traces, no session replay, no breadcrumbs.

| Sent | Not sent |
| --- | --- |
| Exception type (`ValueError`, `IntegrityError`, ...) | Exception message or log text (can hold a customer name, a phone number or an amount) |
| File, function and line of each stack frame inside the app | Local variables, request bodies, headers, cookies, query strings |
| Severity, app version (`release`), environment, the fixed name `pharmacore` | User, IP address, host name, database rows, file paths outside the app |
| Runtime and OS name and version | Anything else the SDK adds: `before_send` rebuilds each event from the allow-list in `backend/app/core/monitoring.py` |

The route in `transaction` keeps its shape but every number becomes `N` (`/api/customers/N/debt`), so a record id never leaves the PC.

`backend/tests/test_monitoring.py` sends a real error through the real SDK with a capturing transport and fails if any of the sentinels in that test (a patient name, a phone number, a token, an IP, a cookie, an install path) appear in the payload.

Because messages are redacted, a report tells you *where* it broke, not *what the data was*. To understand one specific report, ask the pharmacy for the log file from around the same time (see `docs/operations/diagnostics-bundle.md`).

## Cost and accounts

The Sentry account is the owner's. This repository does not create one and holds no DSN. Free tier: one user, 5,000 errors a month, far more than one pharmacy produces.

## Desktop app

The desktop shell (Electron main process) reads the same two variables, so one DSN turns on both the engine and the shell. Set the variable as a user environment variable and restart the app, as above; nothing inside the app needs to change.

What the shell reports: an uncaught exception or an unhandled promise rejection in the main process, which today is the case where the app keeps running with something broken and only the log file knows. The event goes through the same allow-list (`desktop/src/monitoring/sentry.ts`): exception type, frames that keep only the app-relative path (`dist/main.js`), level, release (`pharmacore-desktop@<version>`), environment, and the fixed name `pharmacore`. The Windows user name inside the install path, the PC name, messages, breadcrumbs and the rest of the event are dropped, and `desktop/tests/sentry.test.ts` fails if any of its sentinels reach the payload.

## The page inside the window

The page (what the pharmacist actually clicks) reports to the engine, not to Sentry: `POST /api/monitoring/client-event`, same origin. The page sends the exception type, the code location of each frame and the route it was on; never the message, a form value or a token. The engine rebuilds the report with the same allow-list as everything else, so the same rule holds: only the type, the frame locations, the level, the version, the environment and the masked route leave the PC.

With error reporting off, that route answers `204` and does nothing. It is open on purpose, because the page can crash on the login screen before anyone has a token. It stores nothing, is capped at 16 KB, and answers `429` after 30 reports a minute. The page itself keeps to one report per distinct failure and at most 10 per page load (`frontend/src/shared/lib/monitoring.ts`), so a render loop cannot flood anything.
