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

## Medicine list pagination and trigram search indexes

Measured on local PostgreSQL 14.25 (UTF-8, C.UTF-8 collation) with the 50k seed (`backend/scripts/perf_seed.sql`: 50,020 medicines, about 50,005 customers). Times are `EXPLAIN ANALYZE` execution time.

| Query (ILIKE over all search columns) | Before (seq scan) | After (pg_trgm GIN) |
|---|---|---|
| medicines, `para` (page of 100) | 111 ms | 0.26 ms |
| medicines, no match | 105 ms | 0.05 ms |
| customers, Arabic name, 10,000 hits | 92 ms | 17 ms |
| customers, no match | 97 ms | 0.05 ms |
| `GET /api/medicines` with no filter | did not finish in over 2 minutes (50k medicines with all batches; the browser gives up at 30 s) | one page of 100 |

Decisions and sources:
- Offset paging with a stable `ORDER BY name_en, id` (ties broken by id so pages never overlap). Keyset paging would be faster on very deep pages, but a pharmacy list is searched, not scrolled to row 40,000, and it would change the API shape. Response body stays a plain list; the total is in `X-Total-Count` (exposed in CORS).
- Trigram GIN indexes serve `ILIKE '%term%'` (https://www.postgresql.org/docs/current/pgtrgm.html). Extension needs a UTF-8 aware collation: in the plain `C` locale pg_trgm ignores non-ASCII, so Arabic would silently skip the index. The test database must be created with `lc_collate`/`lc_ctype` `C.UTF-8` or `en_US.UTF-8`.
- Terms shorter than 3 characters cannot use a trigram index; PostgreSQL falls back to a scan, which is still correct.
- Migration 0009 and the `create_all` hook build the trigram indexes when `pg_trgm` can be created, and plain btree indexes on the same columns when it cannot (no contrib, or a role that may not create extensions), so the install never dies over an optional extension; SQLite is untouched. Fresh PostgreSQL installs get the indexes through `create_all` too.
- Repro: `DATABASE_URL=... python scripts/perf_search.py`.

## What is left

- Medicines are paged now. POS and the pickers still load the whole catalogue (page by page) once; a server-side search picker would be the next step for catalogues over about 20k items.
- `/api/reports/analytics` with no dates scans all history on purpose; the UI should send a date range
  (a 30-day sale-item aggregate measured 38 ms of database time).

## SQLite desktop engine at 100k medicines and 1M sale items

Repeat with `python scripts/perf_sqlite_load.py` from `backend/` (self contained, builds a scratch database in a temp
folder, about 30 seconds; flags `--meds`, `--sale-items`, `--pos-threads`, `--pos-sales`, `--keep`). Measured on one CPU core,
in-process TestClient, SQLite WAL, 100,000 medicines, 200,000 batches, 200,000 sales, 1,000,000 sale items (240 MB database).

| Endpoint | Before | After | Note |
|---|---|---|---|
| `/api/reports/product-movement` | crash: `too many SQL variables` | 0.66 s | SQLite allows 32,766 bound values; the report sent one id per medicine. Now loads only the rows shown |
| `/api/reports/branch-comparison` | 0.57 s | 0.17 s | read 3 columns per sale instead of whole Sale objects |
| `/api/reports/expiry-by-branch` | 0.45 s | 0.18 s | read 4 columns per batch instead of whole batch objects |
| `/api/reports/analytics` (90 days) | 1.98 s | 1.87 s | small gain: only the 24 shown medicine rows are built, the rest is row reading for 100k distinct medicines sold |
| `/api/reports/profit-loss` | 0.27 s | 0.03 s | migration 0021 `stock_movements(reference_type, reference_id, created_at)`: the first-refund lookup scanned 1M movements |
| `/api/finance/summary` | 0.09 s | 0.02 s | same index |
| `/api/customers?limit=50` | 0.024 s | 0.008 s | migration 0021 `sales(customer_id, created_at)` |
| alert scan (`scan_alerts`, runs in the background) | crash: `too many SQL variables` | 0.8 s | one id per active medicine in an IN list; now one joined column query, names only for the low ones (test added) |
| `/api/dashboard/summary` | 0.99 s | 1.07 s | loads every active medicine (teammate area, see teammate-handoff #16) |
| `/api/kpi/owner-digest` | 0.72 s | 0.42 s | low-stock comparison moved into SQL (HAVING) instead of 200k rows in Python |
| `/api/reports/employee-sales` (30 days) | 0.31 s | 0.07 s | columns instead of Sale objects. Also a crash fix: with more than 32,766 completed invoices in the period it sent one id per invoice in an IN list and failed on SQLite; now a join (test added) |
| `/api/reports/analytics` (all time) | 1.83 s | 1.93 s | scans all history on purpose |
| `/api/expirations` | 10.5 s | 10.2 s | 70 MB unpaginated response (teammate-handoff #17) |
| POS, 4 cashiers + 1 writer | 86 sales/s, p95 50 ms | 86 sales/s, p95 51 ms | no failures |

The benchmark now also seeds 1M stock movements and 20k customers (database 423 MB). Run to run noise is about 10 percent. Further findings and fixes follow in separate pull requests.

## Delivery queue (page 5)

`GET /api/delivery/queue` builds a full invoice for every open order, so the old code paid about eight queries
per order on top of the order itself (branch, customer, cashier, insurance claim, payments, controlled
dispensing, items, return items), plus one for the handovers and one for the event log. A busy branch therefore
got slower with every delivery it took, on a screen the driver refreshes after each action.

Measured in-process (TestClient) on SQLite, one branch, orders written straight to the database:

| Open orders | Queries before | Queries after | Time before | Time after |
|---|---|---|---|---|
| 5 | 40 | 8 | 12 ms | 12 ms |
| 200, no lines on the invoice | 1405 | 8 | 357 ms | 52 ms |
| 200, three lines each (600 lines) | 2005 | 10 | 500 ms | 70 ms |

What changed: the queue loads the invoice graph with `joinedload`/`selectinload` up front (without it every order
lazy-loaded its own branch, customer, cashier, claim, payments, controlled dispensing, items and return items,
plus a handover query, an event query and a driver query: ten queries per order), sums each order's
handovers in one grouped query (`SUM` in SQL instead of loading every remittance row into Python), and reads all
of the orders' delivery events in one query with the driver joined. `GET /api/sales/{id}/delivery` (the history)
reads its events directly instead of serialising the whole invoice first: 12 queries down to 4.

`backend/tests/test_delivery_queue_perf.py` pins the count (equal at 5 and 200 open orders) and the payload.
The response shape is unchanged. The queue is still unpaginated: 200 open orders is realistic for a busy branch,
2,000 is not, and the whole list is what the driver's screen shows.

## Insurance company statement (page 6)

`GET /api/insurance/companies/{id}/statement` read the sale and then the customer of every claim one by one
(`db.get` per claim), so a company with a year of insured invoices paid two extra reads per line, and each
received payment lazy-loaded its allocations on top. The longer a pharmacy used the system, the slower the
statement screen opened.

Measured in-process (TestClient) on SQLite, claims written straight to the database:

| Claims on the statement | Queries before | Queries after | Time before | Time after |
|---|---|---|---|---|
| 5 | 11 | 5 | 6 ms | 6 ms |
| 300 | 306 | 5 | 58 ms | 18 ms |
| 9 claims + 3 settlements with 9 allocations | 18 | 6 | - | - |

What changed: the claims query carries `joinedload(SaleClaim.sale).joinedload(Sale.customer)` so the invoice
and the customer of every line arrive in the same query, and the settlements load their allocations with one
`selectinload`. The response shape and the totals math are unchanged; the per-claim fallback for a missing
sale is kept.

`backend/tests/test_insurance_statement_perf.py` pins the count (equal at 5 and 300 claims), the settlement
allocations and the exact line and total figures. The statement is still unpaginated: it is a per-company
document filtered by date, and a company with 300 claims prints the whole sheet anyway.
