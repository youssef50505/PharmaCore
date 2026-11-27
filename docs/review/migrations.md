# Review: Alembic migrations (0001 to 0012) and env.py

Reviewed line by line on 2026-11-27. Method beyond reading: full upgrade, downgrade to 0001 and upgrade again on SQLite and on a real local PostgreSQL 16 (zero schema drift against the models via `compare_metadata`, row counts and money sums identical after the round trip on a seeded database: 320 rows in 39 tables). The local PostgreSQL has no pg_trgm, so the 0009 index step was stubbed for that run only; 0009 itself was read and its abort message checked.

| File | Reviewed | Findings | Result |
|---|---|---|---|
| env.py | yes | On SQLite, `PRAGMA foreign_keys=OFF` was never switched back, so the pooled connection kept foreign keys off for the app when migrations ran in-process (safe_upgrade). | Fixed: restored in `finally`, test `test_foreign_keys_are_on_again_after_a_migration_run_on_the_app_engine` |
| 0001 baseline | yes | Builds from the current models by design, so every later revision must be idempotent (they are). On PostgreSQL it also needs pg_trgm (clear abort message). Downgrade refuses on purpose. | Left, documented |
| 0002 widen weekly_off | yes | None. Round trip ok. | Clean |
| 0003 payroll locks | yes | None. Skips when create_all made the table. | Clean |
| 0004 shift and rota guard | yes | None. Pre-flight lists offenders, deletes nothing, downgrade uses IF EXISTS. | Clean |
| 0005 bonus unique, idempotency keys | yes | None. Abort on duplicates tested on PG and SQLite. | Clean |
| 0006 register FKs | yes | None. Orphan pre-flight, real constraint name looked up on PG. | Clean |
| 0007 supplier payment branch | yes | Downgrade swallowed a failing DROP INDEX with try/except. The app start-up ALTER can add the column without the index, so the downgrade failed (SQLite KeyError, PostgreSQL aborted transaction). | Fixed: index dropped only if it exists, test `test_0007_downgrade_works_when_the_index_is_missing`, reproduced and re-checked on PG |
| 0008 cash-out expense FK | yes | None. | Clean |
| 0009 pg_trgm indexes | yes | None. Aborts without pg_trgm, IF NOT EXISTS / IF EXISTS, no-op on SQLite. | Clean |
| 0010 revoked tokens | yes | None. | Clean |
| 0011, 0012 money NUMERIC | yes | Checked whether a too-large value in a later table leaves earlier tables rounded: it does not (SQLite and PostgreSQL both roll the whole run back; verified with a real run). | Clean |
| single head | yes | `alembic heads` returns one head (0012). Covered by `test_migrations.py`. | Clean |

Left for a product decision: none.

## Refactor (no behavior change)

- 0011 and 0012 each carried a 50-line copy of the same `_convert` function, including an `if is_pg ... else ...` whose two branches were identical (dead code). Both now call `convert_money_columns` in `backend/app/migration_helpers.py`, split into small steps (existing columns, range check, rounding, PostgreSQL ALTER, SQLite batch).
- 0006 and 0008 each had their own copy of the PostgreSQL constraint-name lookup. Both use `real_fk_name` from the same module.
- Check: existing migration tests unchanged and green; up, down to 0001, up on SQLite and PostgreSQL with a seeded database gives identical row counts and money sums and zero schema drift.
