# Review checklist: auth, security, users/roles/permissions, settings, audit, backup/restore, export/import

Reviewed line by line for: logic bugs, edge cases, money/rounding, auth/role gaps, races, error handling, dead code, missing tests.
Fixes are in small PRs with the test first. "Left" items have a reason.

| File | Reviewed | Findings | Result |
|---|---|---|---|
| backend/app/security.py | yes | login throttle: two simultaneous first failures could collide on the primary key (500). `.secret_key` was written with the default umask, then chmod. | Fixed in #459 (retry once; file created 0600). Test: `test_review_throttle_race.py` |
| backend/app/permissions.py | yes | `manage_drawer` and `see_shift_figures` are applied by `_apply` but are not in `CAPABILITIES`/`OVERRIDE_KEYS`, so the owner cannot grant or deny them per user. `role == "admin"` checks vs `is_owner`. | Left: adding capabilities changes the permission matrix and the staff UI, and the role cut to 4 is in progress. The admin/owner naming belongs to the role-rename work. |
| backend/app/settings_rules.py | yes | Eight keys had no validator: `payroll_hours_divisor`, `overtime_multiplier_day/night`, `backup_auto_enabled`, `backup_interval_hours`, `backup_keep_last` (and the attendance auto-checkout pair). A negative divisor gave negative payroll. | Fixed in #457 for the payroll and backup keys. Test: `test_review_auth_settings.py`. Left: attendance auto-checkout keys (owned by attendance; low risk). |
| backend/app/backups.py | yes | Snapshot files were created with default permissions. | Fixed in #457 (chmod 0600 before the atomic replace). |
| backend/app/data_export.py, routers/data_export.py | yes | Secrets blank, audited, temp file removed, guarded. Clean. | none |
| backend/app/guards.py | yes | Burst limit plus single-flight lock are correct. Clean. | none |
| backend/app/integrity.py, routers/system_status.py | yes | Read-only, owner-only, capped at 5000 ids per check. Clean. | none |
| backend/app/routers/setup.py | yes | Clean. | none |
| backend/app/routers/admin.py (users, permissions, audit, backup/restore, settings) | yes | Scoped manager rules, last-admin guard, token_version bump on reset/deactivate, restore confirm + dry run + safety copy all hold. `list_users` runs one sales query per user (performance only). Permission update has no ETag/WRITE_LOCK (low risk). | Left: performance and concurrency notes only. |
| backend/app/routers/core.py (login) | yes | Same cost for unknown user, throttle, audit, capped notifications. Clean. | none |
| backend/app/routers/quick_switch.py | yes | Wrong PIN returns 403, branch boundary matches the roster, throttle per user and IP. Clean. | none |
| backend/app/routers/sessions_api.py | yes | `list_sessions.total_minutes` sums only the returned page. | Left: cosmetic. |
| backend/app/idempotency.py | yes | Token signature is verified before keying; stale and busy rows handled. Clean. | none |
| backend/app/config_checks.py, db_constraints.py, errors.py, dedupe.py, database.py, safe_upgrade.py | yes | Clean. | none |
| backend/scripts/import_export_zip.py | yes | A row-count mismatch was reported after the data was already committed. The database then had users, so a retry was refused. | Fixed in the import PR (counts checked inside the transaction, rolled back). Test: `test_review_import_atomic.py` |

Known environment note: `test_data_export`, `test_diagnostics`, `test_migrations` need alembic, which is missing in the review sandbox. They fail the same way on main.

## Refactors (behavior unchanged, existing tests kept)

- `routers/admin.py` `restore_backup` (about 100 lines) split into `_restore_postgres`, `_restore_sqlite` and `_record_restore`; the route now only validates, picks the kind and returns.
- `routers/admin.py` `_update_user_locked` split: `_check_user_edit_allowed` (role, branch, owner, last-admin, self rules), `_check_employment_edit` (owner-only dates) and `_audit_user_changes` (pay and privilege audit rows). Order of checks and audit rows is unchanged.
- Removed unused imports in `permissions`, `backups`, `integrity`, `guards`, `idempotency`, `quick_switch`, `sessions_api`, `setup`, `routers/data_export`.
- Left: `routers/admin.py` still holds finance, reports, notifications and branches next to users and backups. Splitting it into modules means touching teammate areas, so it is proposed, not done: `users.py`, `backup_api.py`, `settings_api.py` can move out of it without shared state.
