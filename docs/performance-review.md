# Performance under load

Measured on PostgreSQL 16 (local, one connection pool, in-process TestClient so no network time), with
50,020 medicines, 100k batches, 200,060 sales and 400,123 sale items spread over a year.
Repeat it with `scripts/perf_seed.sql` and `scripts/perf_bench.py` (see the headers of both files):

    DATABASE_URL=postgresql+psycopg2://... python scripts/perf_bench.py --setup
    psql ... -f scripts/perf_seed.sql
    DATABASE_URL=... python scripts/perf_bench.py 3

## Numbers (best of 2 runs, seconds)

| Endpoint | Before | After this PR | Note |
|---|---|---|---|
| `/api/kpi/owner-digest` | 1.00 | 0.21 | low-stock count loaded 50k Medicine objects; now one joined query |
| `/api/reports/analytics` (all time) | 3.54 | 1.60 | loaded 200k whole Sale rows; now only the 3 columns it uses |
| `/api/dashboard/summary` | 1.14 | 1.18 | loads every active medicine (medicines/stock code, see teammate-handoff #16) |
| `/api/reports/product-movement` | 1.40 | 1.44 | same pattern (teammate-handoff #16) |
| `/api/reports/branch-comparison` | 0.45 | 0.43 | fine |
| `/api/finance/summary` | 0.21 | 0.22 | fine |
| `/api/reports/employee-sales` | 0.24 | 0.17 | fine |
| `/api/kpi/owner`, daily-closing, profit-loss, sales (limit), audit-logs | under 0.02 | same | fine |
| `/api/expirations` | 5.17 | 5.19 | 35 MB response, unpaginated (teammate-handoff #17) |
| `/api/medicines` | 8.36 | 8.32 | 62 MB response, unpaginated (teammate-handoff #17) |

## Indexes

No new index. I tested `sales(status, created_at)` and a covering `sale_items(sale_id, medicine_id, quantity, line_total)`
on the scratch database. The all-time aggregate stayed at about 220 to 240 ms (it has to read every row) and the
30-day aggregate stayed at 38 ms because `ix_sales_created_at` already serves it. `sales` and `sale_items` are
also POS tables, not owner tables, so a migration there is not mine to add. Owner tables (expenses, audit_logs,
shifts, payroll) are small and already indexed on their filter columns.

## What is left

- Anything that returns every medicine or batch at once is the real limit: it grows linearly and is already
  8 seconds at 50k medicines. Pagination and server-side filtering are the fix, in teammate-owned code.
- `/api/reports/analytics` with no dates scans all history on purpose; the UI should send a date range
  (a 30-day sale-item aggregate measured 38 ms of database time).
