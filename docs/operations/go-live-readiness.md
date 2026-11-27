# Go-live readiness check

One command that answers "is this installation safe to open to real staff?". It is read-only: it reads the
database and the backup folder and writes nothing.

```
cd backend
python scripts/go_live_check.py              # run with the same environment as the server (DATABASE_URL, PHARMACORE_*)
python scripts/go_live_check.py --json       # same result as JSON
python scripts/go_live_check.py --run-drill  # also runs the PostgreSQL restore drill (creates and drops a scratch DB)
python scripts/go_live_check.py --run-verify # also runs scripts/verify.sh (developer machine only, takes minutes)
```

Exit code 1 when any item is FAIL, so it can run from cron or a deploy script. SKIP means "not run here", and the
line says which command runs it. A SKIP is not a pass: run it once before launch.

| Item | PASS when | Fix when it FAILs |
| --- | --- | --- |
| Production config | Secret key set (32+ chars), demo data off, owner password not weak, log level not DEBUG (the same rules as `PHARMACORE_STRICT_CONFIG=1`, see production-checklist.md). Notes if strict mode is not switched on yet. | Set the named variable. |
| Demo data off | `PHARMACORE_DEMO_DATA=0` and none of the demo usernames (pharmacist, cashier, inventory, shift, assistant, delivery) exist | Turn the flag off, deactivate or rename leftover demo accounts. |
| No default passwords | No active user matches a list of known defaults (admin123, password, ...). Checked by hashing the known values, passwords are never printed. | Change the password in Users. |
| Scheduled backups | `backup_auto_enabled` is on, a backup exists, and the newest is younger than 2x the interval + 1h | Turn on Settings > Backups; if the schedule is on but the file is old, the server process is not running or cannot write the backup folder. |
| Data integrity | `scripts/check_integrity.py` finds no error (see data-integrity.md) | Fix the rows it lists, by hand. |
| Restore drill | `pg_restore_drill.py` passes (see restore-drill.md). SKIP unless `--run-drill`. | See restore-drill.md. |
| verify.sh | All merge gates pass. SKIP unless `--run-verify`. | See TESTING.md. |

## Open blockers in other lanes

The report ends with the numbered gaps in `docs/teammate-handoff.md` (medicines, stock, POS, customers areas).
They are not scored, because they are not owner-side config, but the owner should read them before launch. The
list is read from that file, so it stays current when items are added or removed.

## What it does not check

Strict mode itself is opt-in, so a server can pass this check and still start with weak settings if the variables
change later. Turn on `PHARMACORE_STRICT_CONFIG=1` once everything passes. TLS, CORS and the database password
are outside this script (see production-checklist.md and security-production.md).

## First-day checklist in the app

The same data is shown to the owner on the Security and backups page ("تجهيز أول يوم شغل"), from
`GET /api/admin/first-day` (owner only, read-only). Six steps, each PASS or FAIL with what to do next and a button to the
right page:

1. Owner password changed: no active owner account matches a known default.
2. Server secret key set: `PHARMACORE_SECRET_KEY` has 32+ characters and is not a placeholder. Only the server operator can fix this, so it has no button.
3. A backup exists.
4. A backup was checked: at least one `BACKUP_DRY_RUN` audit row (the dry-run button in the backup list). It proves the file opens; the full restore into a fresh database is still `pg_restore_drill.py`.
5. At least one branch.
6. At least one active non-owner employee.

When all six pass it collapses to one green line. It does not replace `go_live_check.py`, which also checks demo data, backups schedule, integrity and the drill.
