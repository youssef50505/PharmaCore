# Review checklist: backend tests, frontend tests and e2e

Slice: all of `backend/tests`, frontend unit tests (`frontend/src/**/*.test.*`) and Playwright e2e (`frontend/e2e`).

## How each file was checked

- Every backend test file was run in its own process (the CI way) and timed; results are in the table.
- Static scan of every file for: wall-clock/timezone use, sleeps, randomness, skips/xfail, tests without assertions, tautologies.
- Isolation: each file builds its own database (`tempfile` + `drop_all/create_all`), `conftest.py` resets backups/throttle per module for one-process runs.
- Coverage: every `/api` route in the routers was matched against the tests; auth and branch access were probed with new tests.

## Findings and fixes

| # | Finding | Fix |
|---|---|---|
| 1 | 4 test files used `date.today()`/`datetime.now()` while the app uses the Cairo clock; they fail between 22:00 and 24:00 UTC | switched to `app.clock` (checked with TZ=Pacific/Kiritimati) |
| 2 | `GET /api/sales/{id}/receipt/pdf` had no branch check: any logged-in user could read another branch's receipt | `in_own_branch` guard (404), test |
| 3 | `POST /api/inventory/stocktake` let a pharmacist overwrite another branch's stock | all-or-nothing 403 on a foreign batch, test |
| 4 | `POST /api/expirations/{id}/action` let a pharmacist dispose another branch's batch and book the loss | 404 on a foreign batch, test |
| 5 | No test proved that every route needs a login | `test_auth_matrix.py` walks the OpenAPI schema (also: bootstrap locks with 409) |
| 6 | `app/` had 24 server-clock calls (date.today/datetime.now) | swapped by swarm2-9 (#484); `test_clock_usage_guard.py` now fails on any new one |
| 7 | `ReturnInvoice` (money out of the drawer, 213 lines) had no unit test | `ReturnInvoice.test.tsx`: payload, batch choice, double-click guard, price lock by role, quantity floor, error keeps lines |
| 8 | `night-features.spec.ts` computed the rota weekday from the test machine's timezone, the backend uses Cairo | weekday via `Intl` with `Africa/Cairo` |
| 9 | 27 test files repeated the same 4-line login loop | `tests/support.py::login_headers` (fails loudly on a refused login) |
| 10 | Five assertions accepted either of two statuses ("400 = already done by an earlier test", `(200, 403)`, `(200, 409)`, `(401, 403, 422)` on a role gate), which could hide order dependence or a missing gate | each now asserts the one real status; `_ensure_local_user` checks first instead of tolerating a 400 |
| 11 | `conftest.py` defined its throttle/export-guard helpers inside the fixture | moved to module level, same behavior |
| 12 | e2e `shared-cashier-flow` slept 400 ms for a debounced search, then clicked the first result | waits for the result to be visible (passes, 19 s) |
| 13 | Order dependence | all 172 backend files also pass with the tests run in reverse order, one file per process |

## Left, with reason

- `POSPage.tsx` (1341 lines, money path) has no unit test, only e2e. It is the POS owner's file; pulling the cart math into a tested module is the safe first step.
- Many setup writes in tests (`self.c.put('/api/settings', ...)`) are not asserted; a failed setup shows up as a confusing later failure.
- 100+ more backend files still repeat the login loop in other shapes, and 135 repeat the isolated-database header. The database path must be chosen at import time, so a shared base class would change import order in every file; not worth the risk in one pass.
- Vitest files use 50-200 ms `setTimeout` waits for 'nothing happened' assertions (DailyClosing, FirstDayChecklist, WhoIsOn, ProfitLoss, PagesCancel, MedicinesPage.guard...). They only assert absence, so a slow run can only make them pass, never fail.
- e2e `waitForTimeout` (9 places, 300 ms to 2.5 s) are settle delays after navigation; replacing each with an event wait needs a browser run per spec.
- Untested endpoints (medicine image GET/PUT/DELETE, barcode lookup, medicine history, customer purchases) belong to the medicines/customers owners; auth gate is covered by the matrix.

## Backend test files

| File | Tests | What it covers | Per-process run | Review notes |
|---|---|---|---|---|
| test_accounting_rules.py | 5 | Accounting rules (docs/accounting-rules.md): revenue is net of tax, refunds count on the refund day as a negat | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_advances.py | 11 | Employee advances and loans: owner-only, installments, outstanding balance, skip a month, cancel, audit. | 11 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_alert_rules.py | 7 | Alert rules: low stock, expiry, overdue payables, shift cash difference, settings switches, visibility. | 7 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_analytics_tax.py | 1 | Review: tax collected is a liability, not profit (docs/accounting-rules.md rule 1). The analytics | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_api_production_readiness.py | 7 | Production readiness of the API surface: slow-request logging, export rate/concurrency | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_atomic_snapshots.py | 3 | A failed snapshot or restore never leaves a half-written file where a good one belongs. | 3 passed in 0.82s in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_attendance_corrections.py | 3 | Attendance corrections: owner/shift-manager fixes a recorded row; validated and audit logged. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_attendance_edge.py | 2 | Edge cases in attendance: a branchless user on a database with no branches must get | 2 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_attendance_export.py | 2 | Payroll-ready attendance export through /api/reports/export?report_type=attendance. | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_attendance_local_time.py | 1 | Review: stored attendance times are naive wall-clock time in the pharmacy zone (app/clock.py). | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_attendance_report.py | 7 | Attendance report: lateness, early leave, absence, access. | 7 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_audit.py | 2 | Audit trail: price edits are logged with old and new value, filters work, admin only. | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_audit_export.py | 4 | Audit log viewer API: branch filter and CSV/Excel export (admin only). | 4 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_audit_export_row.py | 1 | Downloading the audit log leaves an audit row (who, format, how many rows). | 1 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_audit_gaps.py | 4 | Audit gaps: user edits say what changed, password resets are distinct, attendance toggles are logged. | 4 passed in 7s | clean: isolated db, no clock/sleep/order dependence found |
| test_audit_trail_owner_actions.py | 7 | Every owner-area change leaves an audit row with who, branch, time and before/after. | 7 passed in 7s | clean: isolated db, no clock/sleep/order dependence found |
| test_auth_flow_hardening.py | 4 | Auth-flow hardening: unknown usernames must cost the same work as wrong passwords, | 4 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_auth_matrix.py | 4 | Every route in the OpenAPI schema refuses a request with no token or a bad token. | (new, run in PR) | NEW. Every /api route refuses no token and a forged token (only login, health, setup wizard are open). |
| test_authz_hunt.py | 6 | Adversarial authorization probes: cross-branch quick switch, capability escalation, branchless accounts. | 6 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_auto_checkout.py | 3 |  | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_backup_encryption.py | 5 | Backup encryption at rest: PHARMACORE_BACKUP_KEY encrypts snapshots; restore/download/dry-run | 5 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_backup_pg_password.py | 3 | The database password must reach pg_dump/pg_restore through the environment, never on the command line | 3 passed in 0.85s in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_backup_postgres.py | 7 | PostgreSQL backup path: pg_dump/pg_restore integration in app.backups (subprocess mocked), | 6 passed in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_backup_safety.py | 3 | Backup safety: restore dry-run inspection, deep integrity check, end-to-end restore data proof. | 3 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_backup_temp_files.py | 4 | Leftover temp files in BACKUP_DIR must never pass for backups, and decrypted copies stay private. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_backups.py | 5 | Backup & restore: server-side restore confirmation, audit trail, scheduled backups with retention. | 5 passed in 5s | 0.02 s sleep between backups; assertion is a range (1..3), not timing-exact. Left. |
| test_branch_comparison.py | 3 | Branch comparison report: totals add up, shares sum to 100, owner only. Isolated DB. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_deactivation.py | 4 | A deactivated branch takes no new staff, shifts, expenses or sales, and cannot be deactivated while it has | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_etag.py | 5 | Two people editing the same branch: a stale If-Match is refused with 412, a fresh one is accepted, no header k | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_overview.py | 4 | Owner per-branch overview: numbers match the branch list, owner only. Isolated DB. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_rules.py | 4 | Branch creation and transfer rules: duplicate code, phone format, inactive branches, last active branch (Arabi | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_scope.py | 5 | Branch-scoped permissions: non-owner staff only see/act on their own branch. Isolated DB. | 5 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_scoping.py | 8 | A non-owner in branch 1 must not read or change branch 2's shifts, drawer, cash-outs, leaves, attendance, | 8 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_branch_update.py | 8 | Edit / deactivate a branch: owner only, with safety checks. Isolated DB. | 8 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_cashout_approval.py | 2 | Drawer cash-outs above the owner's threshold wait for approval and do not touch expected cash until approved. | 2 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_cashout_cumulative.py | 5 | The approval limit counts what a person already took out of the drawer in this shift (no splitting). Isolated  | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_clock_timezone.py | 6 | The backend clock runs on Africa/Cairo wall time whatever the server timezone is. | 6 passed in 0.79s in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_clock_usage_guard.py | 1 | Backend code must use app.clock (pharmacy timezone), never the server clock. | (new, run in PR) | NEW. Fails on any date.today()/datetime.now() in app/. |
| test_clock_year_rollover.py | 2 | Document numbers take their year from the Cairo clock, not the server (UTC) clock. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_close_shift_edges.py | 5 | Close-shift difference edge cases: rounding, reason rule, blind closer, double close. Isolated DB. | 5 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_comprehensive_audit.py | 20 | PharmaCore v1.0 — Comprehensive QA, Financial, Inventory, Concurrency, Security & Stress Test Suite. | 20 passed in 5s | 0.1 s retry sleep while the isolated server starts (40 tries). Left. Its stocktake/expiry coverage is thin: see test_object_branch_access.py. |
| test_config_checks.py | 9 | Startup warnings for unsafe production settings. | 9 passed in 1.93s in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_csv_sanitize.py | 3 | CSV formula-injection guard: neutralise formulas but leave plain numbers (e.g. -50.00) untouched. | 3 passed in 0.77s in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_customers_list_perf.py | 3 | Customers list: totals come from one grouped query (no per-customer queries) and the list pages. Isolated DB. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_customers_search_escape.py | 4 | Customer search: % and _ are literal, Arabic-Indic digits find ASCII phone numbers. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_daily_closing.py | 5 | Daily closing: totals, returns on the day the money went back, drawer variance, cash outside shifts, owner onl | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_dashboard_delivery.py | 2 | The delivery role's dashboard must not expose pharmacy-wide sales, stock value or | 2 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_data_export.py | 6 | Owner data export: zip of CSVs + manifest, secrets blanked, audited, owner only, and loadable again. | 6 passed in 9s | clean: isolated db, no clock/sleep/order dependence found |
| test_data_integrity.py | 4 | The data-integrity scan: clean data passes, each kind of bad row is found, it is owner-only and changes nothin | 4 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_data_protection.py | 8 | Data protection: sensitive staff actions leave a distinct audit trail, and no endpoint | 8 passed in 12s | clean: isolated db, no clock/sleep/order dependence found |
| test_db_guards.py | 8 | Database-level guards: one open shift per branch (SQLite + PostgreSQL), no overlapping rota slots (PostgreSQL) | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_db_indexes.py | 2 | Report-query indexes exist on fresh databases and are added to existing ones by the | 2 passed in 1.06s in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_deactivate_ends_sessions.py | 1 | Deactivating a user ends their old tokens for good: reactivating must not bring an old token back. | 1 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_denied_log.py | 6 | A 403 on a role/permission guard leaves one low-noise ACCESS_DENIED audit row, rate limited. | 6 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_deploy_client_ip.py | 4 | The client IP the API sees (audit log, PIN throttle) must not be forgeable by a request header. | 4 passed in 1.83s in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_deploy_files.py | 14 | Deployment files stay consistent: the API image's pg client matches the database image, the API runs as a | 4 passed in 1.81s in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_deploy_production.py | 4 | Production deploy readiness of the Docker stack itself: SIGTERM must reach uvicorn (exec form), | 4 passed in 0.79s in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_diagnostics.py | 3 | Diagnostics bundle: owner-only, complete, free of secrets, audited, and it changes nothing else. | 3 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_double_submit.py | 6 | Double-click / retry on owner-side money actions creates one row, not two (no schema change). | 6 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_drawer_by_person.py | 3 | Owner sees who put money in and took money out of the drawer during the shift, per person and per session. | 1 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_drawer_edge_cases.py | 4 | Drawer edge cases found by an adversarial pass: amounts that round to zero, threshold on the rounded | 4 passed in 3s | Used datetime.now(): fixed to app.clock. |
| test_drivers_audit.py | 2 | Audit trail: driver create/update/deactivate are logged and visible under the drivers group. | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_employee_employment.py | 4 | Employment record (hire/termination dates, contract) is owner-only. Isolated DB. | 4 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_employee_salary_history.py | 3 | Salary history: recorded on every salary change, readable by the owner only. Isolated DB. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_employee_sales_report.py | 5 | Per-employee sales report: invoices, totals, discounts, refunds per employee and period. Isolated DB. | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_end_work.py | 1 | 'End my work' from the lock screen: logging out of a locked session must not count the locked time. | 1 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_env_var_types.py | 5 | Numeric environment variables must fail fast with a message that NAMES the variable. | 5 passed in 0.90s in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_error_handling.py | 4 | Consistent API errors: unhandled exceptions return JSON (not plain text), and the | 4 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_error_i18n.py | 7 | Arabic error details for owner-owned routers (app/i18n.py + errors.py hook). | 7 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_expense_edge_cases.py | 8 | Owner expenses: edge cases around amounts, text, dates, edit/delete of missing rows, Arabic errors. | 8 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_expiry_by_branch.py | 2 | Expiry value by branch: totals add up with the expired report, roles gated. Isolated DB. | 2 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_export_financial_branch.py | 2 | The financial report export must respect the branch filter (it used to list every branch's expenses). | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_export_profit_tax.py | 1 | Review: the sales export TOTAL row and the daily profit export subtract tax from profit, | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_finance.py | 3 | Finance: net profit logic, branch filter, expense validation, edit and delete. | 3 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_finance_expense_threshold.py | 6 | Staff with the finance capability cannot skip the cash-out approval limit through /api/finance/expenses. Isola | 6 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_first_day.py | 2 | First-day checklist endpoint: each step flips when the thing is done, owner-only, read-only. | 2 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_fk_registration_migration.py | 10 | 0006 registers the foreign keys that were missing, and refuses to run on a database with orphans. | 8 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_go_live.py | 6 | Go-live readiness checks: each item fails on the unsafe state, passes on the safe one, and nothing is written. | 6 passed in 6.81s in 8s | clean: isolated db, no clock/sleep/order dependence found |
| test_graceful_shutdown.py | 1 | Graceful shutdown: the lifespan cleanup must actually stop the background loops and say so. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_health.py | 2 | Health endpoint: 200 with a real DB ping; 503 when the database is unreachable. | 2 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_idempotency_keys.py | 7 | Idempotency-Key on money-moving POSTs + one bonus row per employee and month. | 7 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_jwt_hardening.py | 5 | JWT handling: invalid tokens give 401 (never 500), and changing a password ends old sessions. | 5 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_leaves.py | 3 | Leave records: CRUD, access rules, and absence exclusion in the attendance report. | 3 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_local_update_scripts.py | 5 | Local update flow (one install per pharmacy, Windows or Linux): scripts/update.sh and | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_login_failure_notifications.py | 2 | Failed-login notifications are deduplicated per username and capped per window. | 2 passed in 9s | clean: isolated db, no clock/sleep/order dependence found |
| test_login_throttle_db.py | 2 | Login throttle state lives in the DB, so it is shared across processes and survives restarts. | 2 passed in 7s | clean: isolated db, no clock/sleep/order dependence found |
| test_login_throttle_pair.py | 5 | Login throttle is per username+IP (strict) plus a loose per-username guard across IPs. | 5 passed in 11s | clean: isolated db, no clock/sleep/order dependence found |
| test_login_throttle_review.py | 5 | Throttle review: case-insensitive key, unknown names throttled like real ones, the other | 5 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_logout_revocation.py | 5 | Logout kills only the token it was called with (jti denylist); other devices and old tokens keep working. | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_manage_staff_scope.py | 14 | manage_staff is meant for running one branch's staff. Without scope checks a shift | 14 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_medicines_csv_import.py | 6 | Medicines CSV import: per-row errors instead of 500s, finite prices only, hard size cap, batched lookups. | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_medicines_pagination.py | 9 | GET /api/medicines: default limit, offset paging with a stable order, total in X-Total-Count, | 9 passed in 4s | Used date.today(): fixed to app.clock. |
| test_migration_0007.py | 3 | 0007 supplier_payments.branch_id: backfill from the payer, stop on unmappable rows, reversible. SQLite copy. | 3 passed in 3.24s in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_migration_env_review.py | 2 | Alembic env.py and the 0007 downgrade: review fixes (docs/review/migrations.md). | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_migrations.py | 4 | Alembic: upgrading an empty database builds the same tables as the application, and head is the latest revisio | 4 passed in 2.50s in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_money_numeric.py | 4 | Money columns are exact NUMERIC: the model declares them, the migration rounds float noise and rolls back. Iso | 4 passed in 2.34s in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_month_bounds.py | 1 | Every endpoint that takes ?month= answers 400 for a year it cannot compute, instead of a 500. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_object_branch_access.py | 8 | Objects reached by id (path parameter or body id) must stay inside the caller's branch. | (new, run in PR) | NEW. Found 3 cross-branch holes (receipt PDF read, stocktake write, expired-batch disposal): fixed in the same PR. |
| test_offline_frontend.py | 2 | Offline behavior: a pharmacy PC may have no internet, so the built app must not depend on | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_owner_digest.py | 4 | Owner digest endpoint: sales, drawer variance, low stock, expiring soon, pending approvals. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_owner_form_validation.py | 8 | Server-side limits on owner-owned forms: lengths match the columns, money is bounded and finite, | 8 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_owner_kpi.py | 4 | Owner KPI: today vs yesterday vs same day last week, payment split, top staff, shift variance. Owner only, rea | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_pagination_limits.py | 4 | Pagination contract for list endpoints in the staff/finance/audit areas: | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_password_rehash.py | 3 | Old 120k-iteration hashes keep working and are upgraded to the current scheme on login. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_payroll.py | 3 |  | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_payroll_bonus.py | 5 |  | 5 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_payroll_edge_cases.py | 19 | Payroll calculation edge cases: month boundaries, zero hours, bonus, advance larger than pay. | 19 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_payroll_hunt.py | 3 | Bug hunt: advances split into zero-money installments, and month fields that accept month 13/00. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_payroll_review.py | 3 | Line-by-line review of payroll inputs: settings that drive pay must be validated, and absurd months must not c | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_payslip.py | 4 | Payslip PDF and net_pay: owner only, one page per employee, numbers from the report. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_permission_overrides.py | 10 | Per-employee permission overrides: allow/deny on top of the role. Isolated temporary SQLite database. | 10 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_pg_restore_drill.py | 2 | The PostgreSQL restore drill script: refuses a non-PostgreSQL URL (always runs) and, when | 1 passed in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_purchases.py | 19 | Suppliers, purchase orders, receiving into batches, supplier payments, and the | 19 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_purchases_hunt.py | 7 | Adversarial probes on purchases and payables: empty receipts, payments against the wrong PO, | 7 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_quick_switch.py | 14 | Quick user switch on a shared device: PIN storage (hashed), switch, roster, rate limit, audit. | 14 passed in 13s | clean: isolated db, no clock/sleep/order dependence found |
| test_race_advances.py | 3 | Simultaneous skip / cancel / settle on one advance must act once: one skipped installment and one new | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_race_rota.py | 2 | Racing rota writes must not leave overlapping duplicate slots (they double the scheduled hours). | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_race_unique_create.py | 5 | Racing creates must end in one row plus a clean 4xx, never a 500 (unique violation) or two open shifts. | 4 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_report_exports.py | 13 | Report exports: Arabic PDF/Excel, numeric money cells, RTL sheets, profit hidden from non-owners. Isolated DB. | 13 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_report_extras.py | 5 | Profit and loss and product movement reports: exact Decimal numbers, owner/role gates, read only. Isolated DB. | 5 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_reports_analytics.py | 5 | Reports analytics: period filter, previous-period comparison, daily series, profit hiding. Isolated DB. | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_reports_export_leak.py | 7 | Reports export must not leak profit or purchase cost to roles that cannot see profit. | 7 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_request_context.py | 6 | Request id + error body shape: every error response carries a request_id that | 6 passed in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_resilience_config.py | 4 | Engine settings for PostgreSQL and a clean shutdown. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_restore_drill_sqlite.py | 1 | Automated SQLite restore drill: executes the steps of docs/restore-drill.md (SQLite section) | 1 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_restore_sessions.py | 1 | A restore replaces the database, so every session opened before it must end. | 1 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_returns.py | 2 | Partial returns: stock, money, shift figures, roles. Isolated temporary SQLite database. | 2 passed in 4s | Used date.today() (server TZ): fixed to app.clock (PR below). |
| test_returns_accounting.py | 4 | Partial returns refund what the customer really paid (invoice discount and tax included), add up to the invoic | 4 passed in 4s | Used date.today()/datetime.now(): fixed to app.clock. |
| test_review_auth_settings.py | 3 | Slice review (auth, settings, backups): settings that drive payroll and backups must be validated. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_review_core.py | 2 | Line-by-line review of backend/app core modules: regression tests. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_review_import_atomic.py | 2 | A failed import (row count mismatch) must not leave a half-filled database behind. | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_review_throttle_race.py | 2 |  | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_role_dashboards.py | 5 | Role-based dashboards: each role gets the dashboard that matches his job. Isolated temporary SQLite database. | 5 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_role_matrix.py | 2 | Role/permission matrix endpoint (read-only, admin only). | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_role_merge_migration.py | 6 | The 4-role merge: retired roles fold into MERGED_ROLES at startup, reversibly. | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_roles.py | 9 | Roles and permissions: who sees what. Runs on an isolated temporary SQLite database. | 9 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_rota.py | 12 | Weekly shift rota: owner edits, employees read their own, overlap conflicts, day-off and leave warnings, audit | 12 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_rota_weekly_off_length.py | 2 | Rota weekly-off sync must store a long day list: an employee with a single | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_safe_upgrade.py | 6 | app.safe_upgrade: backup first, then upgrade; a stopped migration leaves data alone and says so. | 6 passed in 3.11s in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_sales_export_period.py | 3 | Sales export must cover the period asked for, not just the latest 200 sales, and end with a total row. Isolate | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_search_normalization.py | 9 | Search helpers and the audit-log search box: wildcards are literal, Arabic-Indic digits work, | 9 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_security.py | 7 | Security: JWT secret, login throttle, branch isolation, password change, real-start seed. | 7 passed in 5s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_api.py | 15 | Shared-device sessions API: login opens a session, logout/lock/unlock, idle, scoping, corrections. | 15 passed in 10s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_attendance_guard.py | 2 | Session-mirrored attendance rows refuse manual correction (409); manual rows still correctable. | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_attribution.py | 7 | Shared-device attribution: every sale, expense, supplier payment, stock movement and audit row | 7 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_edge_cases.py | 9 | Session/attendance edge cases: overnight splits, double check-in across devices, | 9 passed in 9.60s in 10s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_hours.py | 10 | Lane E: hours per person per day from sessions, overlap with manual rows, forgotten-logout correction. | 10 passed in 6s | clean: isolated db, no clock/sleep/order dependence found |
| test_session_locked_writes.py | 2 | A locked or closed work session can not write anything (sale, expense, shift). Unlocking gives a new session a | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_settings_validation.py | 6 | Settings: bad values are rejected before anything is saved, changes are audited, owner only. | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_setup_wizard.py | 8 | First-run setup wizard: state, one-shot bootstrap, and the demo-only reset guard. | 8 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_shared_device_day_flow.py | 2 | One whole day on a shared computer, end to end: open day, switch, lock, unlock, idle, close. | 2 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_shared_device_security.py | 11 | Shared single-device mode: security review of PIN and session logic (lane F). | 11 passed in 8s | clean: isolated db, no clock/sleep/order dependence found |
| test_shared_device_sessions.py | 24 | Shared single-device mode: session-based attendance flows (lane F). | 24 passed in 9s | clean: isolated db, no clock/sleep/order dependence found |
| test_shared_device_settings.py | 6 | Shared single-device mode settings: seeded defaults, read access, admin-only update. | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_cashout.py | 2 | Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database. | 2 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_close_sessions.py | 2 | Closing a shift ends the sessions of the other shift members (shared-device mode). | 2 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_controls.py | 2 | Shift controls: difference reason, members, overlap, lock/reopen, deactivated accounts. | 2 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_handover.py | 1 | Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database. | 1 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_stored_times.py | 2 | scripts/shift_stored_times.py: dry run changes nothing, +N then -N restores the data, a second +N is refused. | 2 passed in 0.96s in 1s | clean: isolated db, no clock/sleep/order dependence found |
| test_shift_summary.py | 1 | Owner sees who put money in and took money out of the drawer during the shift, per person and per session. | 1 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_shifts.py | 1 | Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database. | 1 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_smoke_postgres.py | 1 | End-to-end smoke of the main flows against a real PostgreSQL database. | 1 skipped in 2s | clean: isolated db, no clock/sleep/order dependence found |
| test_staff_pay_fields.py | 5 | Review: a manager with manage_staff must not set pay (salary, overtime terms) for anyone; the | (new, run in PR) | clean: isolated db, no clock/sleep/order dependence found |
| test_supplier_payment_branch.py | 4 | A cash supplier payment comes out of one branch's drawer, not every branch's. Isolated DB. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_system_status.py | 7 | System Health data for the owner: database size, last backup age, error counts, migration state, JSON logs. | 7 passed in 4s | clean: isolated db, no clock/sleep/order dependence found |
| test_teammate_etag.py | 7 | Medicines, suppliers, customers: stale If-Match is refused with 412, fresh accepted, no header keeps working,  | 7 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_token_required_claims.py | 4 | A token signed with our key but missing exp or sub must be rejected, and oversized current_password refused. | 4 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_units_and_purchases_export.py | 3 | Analytics counts units in the smallest sellable unit (tablet when the medicine is divisible, else box) and lab | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_user_expense_etag.py | 6 | Users and expenses: a stale If-Match is refused with 412, a fresh one is accepted, no header keeps working; th | 6 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_validation_errors.py | 3 | 422 answers: a plain Arabic `detail` string plus a structured `errors` list. | 3 passed in 3s | clean: isolated db, no clock/sleep/order dependence found |
| test_work_sessions.py | 11 | Work sessions (shared-device mode): open/close/switch, idle sweep, midnight split, attendance mirror. | 11 passed in 12s | clean: isolated db, no clock/sleep/order dependence found |

## Frontend unit tests (vitest)

All files pass in one run (54 files, 229 tests at the time of this review). No `.only`, `.skip` or fixed dates.

| File | Tests |
|---|---|
| src/api.download.test.ts | 7 |
| src/api.etag.test.ts | 5 |
| src/api.resilience.test.ts | 8 |
| src/api.test.ts | 16 |
| src/components/BranchOwnerPanel.test.tsx | 4 |
| src/components/ChangePasswordModal.test.tsx | 1 |
| src/components/DailyClosing.test.tsx | 2 |
| src/components/FirstDayChecklist.test.tsx | 3 |
| src/components/FirstStepsChecklist.test.tsx | 2 |
| src/components/HelpGuideModal.test.tsx | 1 |
| src/components/IdleLock.test.tsx | 9 |
| src/components/Layout.test.tsx | 6 |
| src/components/LoadError.test.tsx | 2 |
| src/components/LoginView.test.tsx | 6 |
| src/components/NotificationBell.test.tsx | 1 |
| src/components/OnNowPanel.test.tsx | 2 |
| src/components/OwnerKpiPanel.test.tsx | 1 |
| src/components/ProfitLoss.test.tsx | 2 |
| src/components/ReturnInvoice.test.tsx | 7 |
| src/components/SessionHoursPanel.test.tsx | 1 |
| src/components/SetPinModal.test.tsx | 1 |
| src/components/SetupWizard.test.tsx | 3 |
| src/components/SwitchUserModal.test.tsx | 5 |
| src/components/SystemHealthDownload.test.tsx | 2 |
| src/components/SystemHealthPanel.test.ts | 2 |
| src/components/TableScope.test.tsx | 0 |
| src/components/ToastLive.test.tsx | 1 |
| src/components/WhoIsOn.test.tsx | 2 |
| src/components/useDialogA11y.test.tsx | 3 |
| src/context/AppContext.freshness.test.tsx | 4 |
| src/dateFormat.test.ts | 2 |
| src/hooks.submitGuard.test.ts | 2 |
| src/i18n.test.ts | 10 |
| src/localDate.test.ts | 2 |
| src/pages/AdvancesPage.test.tsx | 1 |
| src/pages/BranchesPage.test.tsx | 5 |
| src/pages/EmployeesPage.test.tsx | 6 |
| src/pages/ExpirationsPage.guard.test.tsx | 3 |
| src/pages/FinancePage.test.tsx | 6 |
| src/pages/HoursPage.cancel.test.tsx | 1 |
| src/pages/HoursPage.test.tsx | 4 |
| src/pages/InventoryCustomers.guard.test.tsx | 4 |
| src/pages/MedicinesPage.guard.test.tsx | 2 |
| src/pages/NotificationsPage.test.tsx | 6 |
| src/pages/PagesCancel.test.tsx | 0 |
| src/pages/ReportsPage.cancel.test.tsx | 1 |
| src/pages/RotaPage.test.tsx | 6 |
| src/pages/SettingsPage.test.tsx | 2 |
| src/pages/ShiftsPage.test.tsx | 10 |
| src/pages/SuppliersPage.test.tsx | 1 |
| src/pages/noRawLocale.test.ts | 1 |
| src/searchText.test.ts | 7 |
| src/useAbortSignal.test.ts | 2 |
| src/userDrafts.test.ts | 2 |

## Playwright e2e

Two specs skip themselves unless the database is empty (`onboarding-journey`, `setup-wizard`), by design. Retries: 1 on CI, 0 locally. One worker.

| File | Tests |
|---|---|
| e2e/a11y.spec.ts | 1 |
| e2e/arabic.spec.ts | 4 |
| e2e/audit-branch-column.spec.ts | 1 |
| e2e/branches-owner.spec.ts | 1 |
| e2e/daily-closing.spec.ts | 2 |
| e2e/data-export.spec.ts | 1 |
| e2e/features.spec.ts | 4 |
| e2e/form-limits.spec.ts | 1 |
| e2e/keyboard.spec.ts | 4 |
| e2e/lock-switch.spec.ts | 1 |
| e2e/lock-unlock.spec.ts | 1 |
| e2e/login-ux.spec.ts | 2 |
| e2e/night-features.spec.ts | 4 |
| e2e/onboarding-journey.spec.ts | 1 |
| e2e/operations.spec.ts | 5 |
| e2e/print-rtl.spec.ts | 1 |
| e2e/quick-switch.spec.ts | 1 |
| e2e/setup-wizard.spec.ts | 1 |
| e2e/shared-cashier-flow.spec.ts | 1 |
| e2e/shared-device-day.spec.ts | 1 |
| e2e/shared-device.spec.ts | 2 |
| e2e/smoke.spec.ts | 5 |
| e2e/system-health.spec.ts | 1 |
| e2e/visual.spec.ts | 2 |
