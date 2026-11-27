# Two people editing the same record (lost updates)

## Problem
Edits are last-write-wins. Two admins open the same branch, both save, and the second save silently erases the first.
Checked in the code: `PATCH /api/branches/{id}` applied whatever it got. Only `Medicine`, `MedicineImage` and `PayrollBonus`
have an `updated_at` column, so most tables have no version to compare against.

## Research (sources read)
- RFC 9110 (HTTP Semantics) section 13.1.1, `If-Match`: a state-changing request can carry the tag of the version the client
  saw; the server must test it first and answer 412 when it does not match. Strong comparison only, so a `W/` tag never matches;
  `*` matches any existing record. https://www.rfc-editor.org/rfc/rfc9110.pdf , https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/If-Match
- Worked FastAPI example with the pitfall that matters: checking the tag and then writing in two steps leaves a race, so the check
  and the write must be one atomic step (compare-and-swap). https://sxz.io/etag-if-match-lost-updates-fastapi-tutorial/
- SQLAlchemy documents the same idea as a version counter (`version_id_col`, `StaleDataError`), which needs a column.
  https://docs.sqlalchemy.org/en/14/orm/versioning.html

## Decision
- No migration and no stored-data change. The tag is a hash of the editable fields (`branch_etag` in `routers/admin.py`), sent in the
  list as `etag`. It does not change when sales or stock figures move, so it does not raise false conflicts.
- `If-Match` is optional: no header keeps the old behaviour, so scripts and older screens keep working. A stale tag gets 412 with an Arabic message.
- Atomic: the check and the write run under `WRITE_LOCK` (one process, covers SQLite) and the row is read `FOR UPDATE` (PostgreSQL, several workers).
  A test fires 6 simultaneous saves with the same tag: exactly one 200, five 412.
- The screen sends the tag it showed; on 412 it shows the message and refreshes the list so the next save starts from the current version.
- Strong tags in the JSON body, not an `ETag` response header, so no CORS exposure is needed.

## Not done / next
- Only branches. Same pattern fits users, employees, expenses. Tables that already have `updated_at` (payroll bonus) could use it directly.
- PostgreSQL row locking was written to the documented behaviour but not run here (no PostgreSQL in this sandbox). Run `PHARMACORE_TEST_PG=... ./scripts/verify.sh` before relying on it with several workers.
- `tests/test_system_status.py::test_migration_states` fails on current main in this sandbox too (migration list order); unrelated to this change.
