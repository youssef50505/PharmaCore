# PostgreSQL deployment prerequisites

Two things a PostgreSQL deployment needs that the app will not install for you. Both fail quietly
enough to be missed: the app keeps serving requests in each case, so the symptom shows up later, on a
backup that is not there or a schema that never got built.

## 1. `pg_dump` and `pg_restore` must be the server's major version

Backups on PostgreSQL are `pg_dump` custom-format files and restores go through `pg_restore`
(`backend/app/modules/platform/backups.py`). The app does not pick a binary: it runs `pg_dump` and
`pg_restore` from `PATH`, so whatever the host provides is what runs.

If that client is a different major version from the server, `pg_dump` refuses to talk to it.

* `POST /api/security/backup` answers **500 `backup_failed`** with the client's own message,
  `pg_dump: error: aborting because of server version mismatch`.
* A branch purge answers **500 `branch_delete_backup_failed`** and purges nothing, because it takes a
  snapshot first. Nothing is damaged, but the purge can never succeed.
* A restore needs `pg_restore` present; when it is absent the app answers 400 `pg_restore_missing`
  (read in the code, not exercised on a host without the binaries).

Because both failures are fail-closed, the app looks healthy while it has no backups and cannot purge a
branch. That is the reason this belongs on a checklist rather than in a log line someone might read.

Check it on the host:

```sh
psql "$DATABASE_URL" -tAc 'show server_version'   # e.g. 16.2
pg_dump --version                                 # must be 16.x, not 14.x or 17.x
pg_restore --version
```

Install the matching client (`postgresql-client-16` on Debian/Ubuntu, `postgresql16` on RHEL-family,
`postgres:16` images ship the matching client), or point `PATH` at the server's own `bin` directory.

## 2. `pg_trgm` (postgresql-contrib) for the fast search indexes

The schema prefers trigram search indexes, which need the `pg_trgm` extension. It is optional: when the
server has no contrib package, or the app's role may not create extensions, the migration completes and
the search columns get plain btree indexes instead, so search stays correct and only gets slower on a
large table. The migration logs a warning naming what to install.

Install `postgresql-contrib` at the server's major version, and make sure the app's role can create the
extension (superuser, or `CREATE EXTENSION pg_trgm;` run once by an administrator), to get the trigram
indexes. A server that gains contrib later converges on the next schema build: the plain index is
dropped when the trigram one is created.

Check it:

```sh
psql "$DATABASE_URL" -tAc "select name, default_version from pg_available_extensions where name='pg_trgm'"
```

One row means it is available and the trigram indexes are built. No row means the contrib package is
missing: the install still completes, with plain btree indexes on the search columns, and the migration
log carries the warning.

## Where these were found

Both were hit while auditing CRUD behaviour against a real PostgreSQL 16 server (see the audit on the
API surface). The version mismatch produced the 500s above. The missing contrib package used to abort the
schema build; since #1544 the install completes and search falls back to plain indexes.
