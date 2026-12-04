# Restore drill / تمرين الاسترجاع

Do this once before the first real customer, and again after any change to backups or the database engine.
اعمله مرة قبل أول عميل، وبعد أي تغيير في النسخ الاحتياطي أو نوع قاعدة البيانات.

A backup that was never restored is not a backup. Use a **copy of the system, never the live pharmacy**.

A backup on the same machine is also half a backup: set up the automatic second copy to an external
drive or a second shop PC first - [operations/offsite-backup.md](operations/offsite-backup.md).

## Before you start
- A staging copy with demo or real-like data (sales, shifts, stock, finance entries).
- Note the current numbers from the app (owner login): today's sales total, medicines count, stock value, drawer expected cash, number of audit entries.

## Steps (PostgreSQL, docker compose)
1. Record the numbers above in a text file.
2. Take the backup:
   `docker compose exec -T db pg_dump -U pharmacore -Fc pharmacore > drill.dump`
3. Check the file is not empty: `ls -l drill.dump` (should be more than a few KB) and `pg_restore -l drill.dump | head`.
4. Break something on purpose: delete a medicine or run a test sale, so the data differs from the backup.
5. Restore:
   `docker compose exec -T db pg_restore -U pharmacore -d pharmacore --clean --if-exists < drill.dump`
6. Restart the API: `docker compose restart api`. Watch the log for startup warnings.
7. Every earlier session ends on restore, so sign in again. Log in as owner and compare every number from step 1. The deliberate change from step 4 must be gone.
8. Log in as cashier and shift roles to confirm users and permissions came back.
9. Write down: date, backup size, restore time, who did it, pass or fail.

## Steps (SQLite, single machine)
1. Stop the API, or use the in-app backup (Security and backups page).
2. Copy the `.db` file to another folder.
3. Change data, stop the API, replace the `.db` with the copy, start the API.
4. Compare the numbers as above.

### Automated drill (SQLite)
`backend/tests/test_restore_drill_sqlite.py` executes these steps through the API on a scratch database:
records the numbers, backs up, breaks data on purpose, restores with the exact-confirmation the endpoint
demands, then proves every number matches, the deliberate change is gone, pre-restore sessions are dead
and owner + cashier can log in. Run it after any change to backups or the restore path:
`cd backend && python -m pytest tests/test_restore_drill_sqlite.py`

## Pass criteria
- All recorded numbers match.
- Login works for every role.
- Restore time is known and the owner accepts it (a small pharmacy should be under 15 minutes).
- The backup is stored **off the machine** (second disk, cloud storage, or another computer).

## Scripted drill (PostgreSQL)
`backend/scripts/pg_restore_drill.py` does steps 2, 3, 5 and 7 into a **fresh scratch database** and never writes to the source:
it dumps the live database, restores into `<name>_drill_<time>`, compares the row count of every table, logs in
on the restored copy, then drops the scratch database.

```
cd backend
DATABASE_URL=postgresql://pharmacore:PASSWORD@localhost:5432/pharmacore \
DRILL_LOGIN=admin:OWNER_PASSWORD \
python scripts/pg_restore_drill.py            # add --keep to keep the scratch database
```
Exit code 0 means every table matched and the login worked. The database user needs CREATEDB, and `pg_dump`/`pg_restore`
must be the same major version as the server (a version mismatch is the usual cause of "server version mismatch"
errors; point `PG_BIN` at the right folder). `tests/test_pg_restore_drill.py` runs it against `PHARMACORE_TEST_PG`
(CI does, on PostgreSQL 16).

Run it after each upgrade and monthly. It proves the dump restores and that users and passwords came back; it does not
replace the human steps above (compare the app numbers, store a copy off the machine).

## Scripted drill with ledger totals (SQLite, runs every night)
`backend/scripts/restore_drill_ledger.py` is the same drill for the database a pharmacy PC really uses, with money in it. It builds a
new pharmacy through the real API (setup wizard, opening balances per supplier and customer, a purchase received and part paid,
cash, card and credit sales, an expense), takes a snapshot with the app's own backup routine, restores it into a clean new file and
compares the two: the row count of every table, the totals of sales, purchases and supplier payments, what suppliers are owed and
customers owe, every ledger account balance (cash 1000 included), the balance sheet, the reconciliation, `PRAGMA integrity_check`,
and that the owner password still verifies on the copy. Exit code 0 only when every number is identical.

```
cd backend
python scripts/restore_drill_ledger.py            # add --json for machine output
python scripts/restore_drill_ledger.py --tamper   # changes one sale on the copy: it must fail
```
`tests/test_restore_drill_ledger.py` runs both on every pull request, and the `Nightly` workflow runs the drill as its own job and
prints the compared numbers in the job summary. On PostgreSQL use `pg_restore_drill.py` above (row counts and login).

## Scheduled backups
The API takes an automatic snapshot every `backup_interval_hours` (setting, default 24) and keeps the newest
`backup_keep_last` (default 14), manual ones included. On PostgreSQL snapshots are `pg_dump` custom-format `.dump` files in the
backup folder (the Docker image includes the client tools). Set `PHARMACORE_BACKUP_KEY` to encrypt them. Copy the folder off
the machine: a snapshot next to the database does not survive losing the disk.

## Known gaps
- The in-app backup, restore and scheduled backup work on both SQLite and PostgreSQL (needs `pg_dump`/`pg_restore` on the server).
- The drill covers the database only. Uploaded files outside the database, if any are added later, need their own copy step.
- Moving to a new machine: the audit trail is sealed with a key derived from `PHARMACORE_SECRET_KEY` (or `DATA_DIR/.secret_key` when the variable is unset). A restored database brings its audit rows but not that key. If the new install uses a different key, `/api/security/audit-logs/verify` reports `hash_mismatch` from the first sealed row even though no data was lost. Copy the same `PHARMACORE_SECRET_KEY` (or the `.secret_key` file) to the new machine before restoring to keep the chain verifiable. Sessions are ended by the restore either way. Checked end to end 2 Dec: backup of a seeded instance restored into a fresh install gave 68 of 71 tables byte-identical (the other 3 differ only by the restore's own token_version bump and DATABASE_RESTORED audit row).
