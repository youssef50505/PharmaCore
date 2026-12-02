# Diagnostics bundle

`GET /api/admin/diagnostics` (owner only, others get 403) returns one JSON file, `pharmacore-diagnostics-<date>.json`.
In the app it is the "تنزيل ملف التشخيص" button on the System Health panel (Security and backups page). Attach the file
to a support request instead of describing the setup by hand.

On the **desktop app** the same button is one-click share: the owner picks where to save the file, then the file
manager opens with the saved bundle selected, ready to drag into WhatsApp, email or a USB stick. Nothing is uploaded
anywhere by the app itself.

## Receiving an upload (later)

`POST /api/diagnostics/inbox` receives a bundle over HTTP, but only when `PHARMACORE_DIAGNOSTICS_INBOX_DIR` is set -
otherwise it answers 404 like any unknown route and a normal install exposes nothing new. It accepts only the strict
bundle shape (JSON object with the fixed sections, at most 5 MB), stores the file in the inbox directory and returns
`{"ok": true}`. This is the receiver a future support deployment (or a troubleshooting laptop on the LAN) enables;
the pharmacy app never sends anything on its own.

| Section | Content |
| --- | --- |
| `versions` | App version, Python, OS, fastapi, starlette, pydantic, SQLAlchemy, alembic, uvicorn, psycopg2 |
| `config` | The values of a fixed list of non-secret flags (demo data, strict config, log level and format, pool sizes). `secrets` lists the secret key, owner password, backup key and `DATABASE_URL` as only `set` or `not set`. CORS origins. |
| `database` | Engine, dialect, size |
| `migrations` | Current and head revision, pending list |
| `last_backup` | Newest file name, time, age, number kept |
| `errors_24h`, `recent_server_errors` | Counts, and the last 20 server errors with request id, time and `METHOD path: ExceptionName` (search the server log by request id) |
| `counts` | Users, active users, branches, audit rows in 24 h |
| `integrity` | The data-integrity scan summary: counts per finding, no row details (see data-integrity.md) |

## What is never in it

Passwords, keys, the database URL or file path, tokens, exception messages, and any customer, staff, sales or medicine
data. Only values from the fixed lists in `backend/app/diagnostics.py` are read, so a new environment variable is not
included until someone adds it there on purpose. `tests/test_diagnostics.py` plants secret values in the environment
and asserts none appears in the file.

Each download writes a `DIAGNOSTICS_DOWNLOADED` audit row (who and when). The endpoint changes nothing else.
