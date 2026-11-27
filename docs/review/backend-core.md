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
