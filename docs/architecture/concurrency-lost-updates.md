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

## Users, employees, expenses (second step)
- Same pattern through one helper, `backend/app/concurrency.py` (`make_etag`, `if_match_ok`). Branches now use it too.
- The tag is a keyed HMAC (SECRET_KEY) of the editable fields, not a plain hash. A manager can read the tag of an employee, and an unkeyed
  hash of a short salary field could be brute-forced offline to reveal it. A test checks the tag does not match a plain hash of the fields.
- Endpoints: `PUT /api/users/{id}` (employees are users), `PUT` and `DELETE /api/finance/expenses/{id}`. Lists return `etag` per row.
- Frontend: `frontend/src/api.ts` keeps the tag of each record from the last list load and sends it as `If-Match` on PUT/PATCH/DELETE of that record.
  The tag stays after a 412, so retrying from a stale screen is refused again until the list is reloaded. No page file needed changes.
- PostgreSQL: run on a real local PostgreSQL (pgserver) with `PHARMACORE_TEST_PG`. Both etag test files pass (11 tests). With the process lock
  removed on purpose, the simultaneous-save tests still pass, so the row lock (`FOR UPDATE`) alone gives one 200 and five 412.

## Medicines, suppliers, customers (third step)
- `PUT/DELETE /api/medicines/{id}` (DELETE = deactivate), `PUT /api/suppliers/{id}`, `PUT /api/customers/{id}` take `If-Match`; lists return `etag` per row.
  Same helper, same rules (optional header, 412, check and write under WRITE_LOCK + FOR UPDATE). The PUT response carries the new `etag`.
- Tags cover only the editable fields. Stock, batches and supplier balance are not in the medicine/supplier tag. The customer tag leaves out
  `debt_balance` because sales and payments move it all day and would cause false conflicts (a test checks this). Debt edits stay last-write-wins, as before.
- Purchase orders have no edit endpoint, so there is nothing to guard. `/api/medicines/{id}/image` is not guarded (no list tag for it).
- PostgreSQL (pgserver): 7 tests pass, also with the process lock removed on purpose.

## Not done / next
- Payroll bonus can use its `updated_at` directly. Customer debt edits and medicine image upload are still last-write-wins.
- `tests/test_system_status.py::test_migration_states` can fail on main in some sandboxes (migration list order); it passed in the last full run.
