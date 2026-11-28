# Review: backend/app services and business-logic modules

Slice: accounting, clock, sessions, session_hours, payslip, guards, concurrency, idempotency, attribution, alerts,
integrity, services, database, main, models and the rest of `backend/app/*.py` (not routers).
Status: reviewed = read in full. PR = fix merged. Left = reason given.

| File | Reviewed | Findings | Fixed / left |
|---|---|---|---|
| clock.py | yes | clean | - |
| accounting.py | yes | clean (N+1 queries in `_return_effects`, performance only) | left: perf only |
| guards.py | yes | `_starts` kept one deque per user forever (tiny leak) | fixed: expired rate memory pruned on acquire (PR: refactor/guards-cleanup) |
| concurrency.py | yes | clean | - |
| session_hours.py | yes | clean | - |
| sessions.py | yes | clean (reviewed earlier, lane A) | - |
| idempotency.py | yes | clean | - |
| attribution.py | yes | clean | - |
| alerts.py | yes | hard-coded `"admin"` in `_visible_base` | left: owner-role migration |
| integrity.py | yes | clean | - |
| database.py | yes | clean | - |
| services.py | yes | `date.today()` x4 used the server date, not the pharmacy date (UTC servers: wrong expiry day near midnight). `near_expiry_days = 60` hard-coded in `serialize_medicine`, ignores the setting | fixed: clock.today (PR in this branch). Left: near-expiry setting needs a signature change in teammate code |
| config_checks.py | yes | clean (strict mode, warnings, env_int/env_float from #438) | - |
| requestctx.py | yes | clean (request id, access log, slow-request WARNING from #433) | - |
| errors.py | yes | clean (Arabic envelope, 422/HTTP/IntegrityError handlers, OpenAPI 401/403 schema) | - |
| i18n.py | yes | clean (exact-match catalog, scanned by test_error_i18n) | - |
| main.py | yes | CORS was the innermost middleware, so the 409 `active_user_mismatch` and idempotency 409/422 answers had no CORS headers (cross-origin browsers could not read them) | fixed: CORS now wraps them |
| schemas.py | yes (money and number fields) | JSON `Infinity` passed plain `ge=0` float checks on supplier payment, sale (amount, discount), medicine and batch prices, PO costs: Decimal maths crashed (500). No upper bound on those money fields | fixed: all request models inherit `_Base` (allow_inf_nan=False). Left: upper bounds (`le=MAX_MONEY`) on teammate-owned money fields (POS, medicines, purchases): a huge finite value still overflows NUMERIC on PostgreSQL (500) |
| settings_rules.py | yes | `payroll_hours_divisor`, `overtime_multiplier_day`, `overtime_multiplier_night` were each defined twice in the dict; the second silently won | fixed: dead first copies removed, behavior unchanged (multiplier 0 to 10 stays valid) |
| payslip.py | yes | clean | - |
| security.py | yes | `branch_scope` checks only top-level `*branch_id` keys of JSON bodies (nested ids rely on each endpoint's own check); hard-coded `"admin"` in a few spots | left: endpoints verified in the authz hunt (#358); owner-role migration |
| requestctx.py, errors.py, session_hooks.py, dedupe.py, search.py, search_indexes.py | yes | clean | - |

## Cleanup round 3 (no behaviour change)
| File | Status | Notes |
|---|---|---|
| backups.py | reviewed, fixed | Removed dead `_pg_url` (test now covers `_pg_conn`, which keeps the password out of the URL); table names are quote-escaped in `inspect_backup`. Left: `pg_restore --list` parsing by column index is brittle. |
| config_checks.py / envvars.py | refactor | `env_int`/`env_float` moved to `envvars.py` (one responsibility per module). |
| config_checks, safe_upgrade, diagnostics | reviewed | clean |
| unused imports | fixed | alerts, attribution, backups, diagnostics, go_live, guards, idempotency, integrity, models, payslip, permissions, requestctx, services, session_hours. `data_export` keeps `models` import on purpose (registers tables). |

## Cleanup round 4 (no behaviour change)
| File | Status | Notes |
|---|---|---|
| go_live.py | reviewed, refactor | The two copies of the default-password scan and the two identical default lists are now one `_on_known_password`. Left: owner checks use the hard-coded "admin" role (role-migration list). |
| system_status.py | reviewed | clean |
| data_export.py | reviewed | clean (streams rows, REPEATABLE READ on PostgreSQL, temp file removed on failure) |
| i18n.py | reviewed | clean |

## models.py (full read)
| Area | Status | Notes |
|---|---|---|
| Money/Price columns, constraints, Attendance, WorkSession, RotaEntry, AdvanceInstallment | reviewed earlier | clean |
| Users, Branch, Leave, SalaryHistory, Sales, Returns, Purchase orders, Payments, AuditLog, Throttle, Idempotency, Payroll bonus/lock | reviewed | no logic bugs. Left, with reason: `purchase_order_items.purchase_order_id` has no index (lookup by order scans; needs a migration, perf only); `users.previous_role` sits between perm_allow and perm_deny (cosmetic, moving it changes column order); `work_sessions` has no unique "one open session per user" index (enforced in code under a lock; an index needs a data-dedupe migration first). |

## schemas.py (full read)
| Area | Status | Notes |
|---|---|---|
| All request models | reviewed | Price, cost, payment amount and debt fields now have `le=MAX_MONEY` and reject NaN/Infinity (test: tests/test_schema_money_caps.py fails if a float money field has no upper bound). Before, a huge finite value overflowed NUMERIC on PostgreSQL (500). |
