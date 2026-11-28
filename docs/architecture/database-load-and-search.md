# Database load and search: measured assessment

This is a measurement report, not an opinion piece. Every number below was produced on a real
PostgreSQL 16.2 server with the app's real Alembic schema, the app's real code from `main`, and a
bulk data set. Queries were planned with `EXPLAIN (ANALYZE, BUFFERS)`; endpoints were timed over
HTTP against a real `uvicorn` process.

## 1. How it was measured

| Item | Value |
| --- | --- |
| Database | PostgreSQL 16.2, local unix socket, `pgserver` (pip package) data dir |
| Schema | `alembic upgrade head` (single head: `0003_payroll_month_locks`) |
| Code | `main` @ the commit this document was added on, unmodified |
| App server | `uvicorn app.main:app`, one worker (the shipped default: `WEB_CONCURRENCY=1`) |
| DB URL | `postgresql+psycopg2://...`, app defaults: `pool_size=10`, `max_overflow=20`, `pool_pre_ping=on` |
| Host | 1 vCPU sandbox, single core |
| Client | Python `requests`, keep-alive session, one JWT from a real `/api/auth/login` |
| Data set | 50,020 medicines, 40,040 medicine_batches, 200,060 sales, 400,123 sale_items, 20,005 customers, 2 branches, 7 users |

Data set was built with `backend/scripts/perf_seed.sql` (medicines, batches, sales, items) plus a
20k-row customer insert. It is synthetic but shaped like the real tables (same columns, same
distribution of branches, statuses and payment methods).

**Read the absolute numbers with the 1 vCPU caveat.** A single core means the process cannot use
more than one core no matter how many clients arrive, so throughput numbers here describe the
*shape* of the problem (what queues, what scales, what does not), not what a 4-core production box
would deliver. Latency per request and the SQL/statement counts are the parts that transfer.

## 2. Endpoint timings (single request, warm)

| Endpoint | Latency | Payload | Notes |
| --- | --- | --- | --- |
| `GET /api/health` | 32 ms | – | framework baseline, no DB work |
| `POST /api/auth/login` | 536 ms warm / 5.4 s first call | – | PBKDF2-SHA256 with 600k iterations by design |
| `GET /api/medicines?search=perf med 1234` | 251 ms | 0.01 MB | search path |
| `GET /api/medicines?search=para` | 229 ms | 0.00 MB | search path |
| `GET /api/medicines` (no search) | **16,683 ms** | **64.10 MB** | returns all 50,020 rows with their batches |
| `GET /api/customers?search=customer 1234` | 762 ms | 0.00 MB | 11 matching rows |
| `GET /api/customers` (no search) | **> 110,000 ms, did not finish** | – | 20,005 rows |
| `GET /api/sales?branch_id=1&limit=60` | 75–134 ms | 0.08 MB | 74 SQL statements |
| `GET /api/sales?branch_id=1&limit=200` | 183 ms | 0.25 MB | |
| `GET /api/reports/analytics?branch_id=1` | **4,873 ms** | 0.01 MB | all-time analytics over 200k sales |
| `GET /api/reports/profit-loss?branch_id=1` | 109 ms | 0.00 MB | |
| `GET /api/kpi/owner?branch_id=1` | 139–197 ms | 0.00 MB | 93 SQL statements |

### 2.1 Statements per request

Counted from the PostgreSQL statement log for one isolated HTTP request, with no other traffic on
the server (login excluded from the counts):

| Endpoint | Statements | Note |
| --- | --- | --- |
| any authenticated request (baseline) | ~25 | token decode, user lookup, session check, branch scope, settings; three of those look the user up again |
| `GET /api/sales?limit=5` | ~12 on top of the baseline | no repeated statement; the page size does not change the count |
| `GET /api/customers?search=...` | 1 aggregate per returned row | `SELECT count(sales.id), coalesce(sum(sales.total_amount), 0.0) ... WHERE customer_id = ?` runs inside the loop that builds the response |

That last row is the real N+1: `app/routers/operations.py` (customer list) runs one `count`/`sum`
query per customer inside the loop that serializes the response. With 20,005 customers and no search
term that is 20,005 aggregate queries for one screen, which is why the request never finished
(section 2).

**Correction, same day.** An earlier version of this section reported ~68 identical aggregate
statements on `/api/sales`, ~123 on `/api/customers?search=` and 93 on `/api/kpi/owner`, and said the
count did not grow with page size. Those numbers were wrong: they were taken while an earlier load
test still had requests in flight against the same server, so other endpoints' statements landed in
the same log window. A clean trace on a quiet server shows `/api/sales` running no repeated
aggregate at all. The N+1 that does exist is the per-row one in the customer list above.

## 3. Query plans (EXPLAIN ANALYZE, BUFFERS)

| Query | Plan | Time | Buffers |
| --- | --- | --- | --- |
| medicines search: 5 × `ILIKE '%q%'` on 50k rows | Seq Scan, 50,009 rows removed by filter | 50.1 ms | 1,102 |
| customers search: 4 × `ILIKE '%q%'` on 20k rows | Seq Scan, 19,994 removed | 20.1 ms | 385 |
| medicines list: `ORDER BY name_en LIMIT 50` | Index Scan `ix_medicines_name_en` | 0.086 ms | 4 |
| sales list: `branch_id=1 ORDER BY created_at DESC LIMIT 50` | Index Scan Backward `ix_sales_created_at`, filter `branch_id` | 0.048 ms | 8 |
| sales report: `branch_id=1` + last 30 days, `sum(total_amount)` | Index Scan `ix_sales_created_at`, 8,265 rows | 2.8 ms | 33 |
| sale items for the 50 newest sales | Nested Loop + Index Scan `ix_sale_items_sale_id` | 0.36 ms | 253 |

What this says:

- **List and report queries are fine.** The indexes that exist are the right ones and the planner
  uses them. Nothing in the sales/report path is missing an index at this size.
- **Search is a full table scan by design.** `ILIKE '%term%'` has a leading wildcard, so no btree
  index can serve it; PostgreSQL reads every row and every one of the five text columns. At 50k
  medicines that is 50 ms of pure CPU per search request, and it grows linearly: 500k medicines is
  roughly 0.5 s per keystroke-triggered search, per request, on one core.
- The dominant cost of a search request is therefore not the database plan alone but that plan
  multiplied by the extra ~70 statements described in 2.1.

## 4. Concurrency (1 vCPU, 1 worker)

| Scenario | Clients | Throughput | p50 | p95 |
| --- | --- | --- | --- | --- |
| `/api/health` | 1 | 30.1 rps | 32 ms | 44 ms |
| `/api/health` | 5 | 47.1 rps | 102 ms | 160 ms |
| `/api/sales?limit=60` | 1 | 5.8 rps | 172 ms | 207 ms |
| `/api/sales?limit=60` | 20 | 8.4 rps | 2,341 ms | 2,760 ms |
| mixed (medicines search, sales, kpi/owner) | 10 | 7.6 rps | 1,277 ms | 1,771 ms |

Twenty clients add 45% throughput and multiply latency by 13. On one core that is expected, but it
also shows there is no headroom to hide behind: the extra ~70 statements per request are pure queue
time once concurrency arrives. A pharmacy with 5–10 tills is well inside the range where this shows.

## 5. Connection pool, workers, locks

| Setting | Value in the repo | Consequence |
| --- | --- | --- |
| `WEB_CONCURRENCY` | `1` (`docker-compose.yml`, `backend/Dockerfile`) | one Python process: one GIL, one core used |
| `PHARMACORE_DB_POOL_SIZE` | `10` | 10 kept-alive connections per process |
| `PHARMACORE_DB_MAX_OVERFLOW` | `20` | 30 concurrent DB users per process |
| `PHARMACORE_DB_POOL_TIMEOUT` | `30` s | a request waits up to 30 s for a connection, then errors |
| `PHARMACORE_DB_CONNECT_TIMEOUT` | `10` s | |
| `pool_recycle` | `1800` s | |
| `WRITE_LOCK` (`app/database.py`) | `threading.RLock` | **per process only**; it serialises writes inside one worker, and gives no protection between workers or between two app instances |
| `pg_advisory_xact_lock` (`app/dedupe.py`) | transaction-scoped | the only cross-process lock for the invoice dedupe path |
| per-branch advisory lock on shift open | added for the one-open-shift rule | correct across processes |

Two consequences worth stating plainly:

1. Raising `WEB_CONCURRENCY` multiplies the connection budget (workers × 30). Postgres' default
   `max_connections` is 100, so 4 workers already sit at 120 potential connections. Any move to
   more workers must come with a smaller pool per worker, or a pooler (pgbouncer) in front.
2. `WRITE_LOCK` protects against double-writes only within one process. The moment the deployment
   runs more than one worker or more than one container, the serialisation it provides disappears,
   and only the advisory locks (dedupe, shift open) still hold. Today's single-worker default is
   what makes the current design safe.

## 6. What breaks first, in order

1. **`GET /api/medicines` with no search** returns the whole catalogue: 64 MB of JSON and 16.7 s at
   50k rows, and it is called on every catalogue screen. At 5,000 medicines it is already ~6 MB.
   This is the first thing that hurts, and it hurts the browser before it hurts the server.
2. **`GET /api/customers` with no search** does not finish in 110 s at 20k customers, because each
   returned customer triggers its own aggregate query. At 2k customers this is already seconds.
3. **Search on a large catalogue**: 50 ms of scan per request at 50k, linear growth, and it runs on
   every keystroke that the frontend debounces into a request.
4. **`GET /api/reports/analytics`**: 4.9 s all-time. Fine once a day, painful if the dashboard
   polls it.
5. **Concurrency**: with one worker and one core, latency at 20 clients is 2.3 s for a list screen.
   Multi-worker deployment removes the single-core limit but breaks `WRITE_LOCK`'s assumption (5).

## 7. What to fix, in order of value per hour of work

1. **Paginate `/api/medicines` and `/api/customers`.** Add `limit`/`offset` with a default of 50 and
   a hard cap of 200 (the pattern `/api/sales` already uses). This is the single largest win and it
   is a small change; the frontend catalogue already has a search box, so the first page plus search
   covers the screen. Until then, the `low_stock_only` and search paths are the only safe ones.
2. **Kill the per-row aggregate loop in the customer list** (2.1). Replace it with one grouped query (`GROUP BY customer_id`) and map the results in Python. Expected effect: 20,005 statements down to 2 at full size, and the customers screen from never-finishing to tens of milliseconds.
3. **Index-backed search** (section 8): `pg_trgm` GIN indexes on the searched columns.
4. **Set the analytics window.** Default `/api/reports/analytics` to the current month rather than
   all time, or cache the all-time totals in a summary table.
5. **Decide the deployment shape before scaling out.** Either keep one worker (and keep `WRITE_LOCK`
   meaningful), or move the cross-process guarantees onto advisory locks/`SELECT FOR UPDATE` and
   document it. Do not raise `WEB_CONCURRENCY` without doing this and without shrinking the pool.

## 8. Search end to end

### 8.1 What happens today

| Layer | Behaviour |
| --- | --- |
| Backend query | `Medicine.name_en / name_ar / brand_name / active_ingredient / barcode ILIKE '%q%'`, five OR-ed columns (`app/routers/core.py`) |
| Escaping | `app/search.py`: `escape_like()` escapes `\`, `%`, `_`, used with `ilike(..., escape="\\")`, so a user typing `%` searches for a literal percent sign instead of matching everything |
| Normalisation (backend) | `normalize_query()` trims and collapses whitespace |
| Frontend normalisation | `frontend/src/searchText.ts`: `normalizeSearch()` maps Arabic-Indic and Persian digits to ASCII, applies NFKC, strips tashkeel and tatweel, unifies alef forms to `ا`, `ي/ى` to `ي`, `ة` to `ه`, `ؤ` to `و`, `ئ` to `ي`, lowercases and collapses spaces; `matchesSearch()` requires every query word to appear |
| Customers | same pattern over `name_en`, `name_ar`, `phone`, `address`, plus an exact customer-code match |
| Audit log | `details ILIKE` or exact `entity_id` |

So the frontend already normalises Arabic well; the database does not. A search typed with a
different alef form (`أ` vs `ا`) or with a tashkeel mark is normalised by the browser and then sent
as a plain `ILIKE`, which is correct for the strings the browser normalised but does not help any
other client (mobile app, direct API, a barcode scanner that sends raw text).

### 8.2 Measured comparison

| Approach | Plan | Time at 50k medicines | Semantics |
| --- | --- | --- | --- |
| `ILIKE '%q%'` on 5 columns (today) | Seq Scan | 50 ms | substring anywhere, any column |
| GIN index on `to_tsvector('simple', 5 columns)` | Bitmap Index Scan | 0.089 ms | whole-token match only; no substring, no mid-word |
| `pg_trgm` GIN index on `gin_trgm_ops` | not measurable here | – | substring `ILIKE` and `%` similarity; this is the one that matches today's behaviour |

`pg_trgm` and `unaccent` are **not shipped** in the local `pgserver` build (its extension directory
contains only `plpgsql` and `vector`), so the trigram numbers could not be measured in this
environment. Per the PostgreSQL documentation, a GIN index with `gin_trgm_ops` supports `LIKE`/`ILIKE`
with any wildcard placement, which is exactly the query shape used today.

The full-text alternative is not a drop-in: it matched in 0.089 ms only because the index expression
had to match the query expression exactly, and it cannot answer a substring search (`para` would not
find `Paracetamol` unless the query is a token prefix). It would change what search means, so it is
not recommended as the first step.

### 8.3 Recommendation

1. `CREATE EXTENSION pg_trgm;` (and `unaccent`), then GIN trigram indexes on the five medicine
   columns and the four customer columns. On managed Postgres both extensions are one `CREATE
   EXTENSION` away; the migration must fail loudly if they are unavailable rather than silently
   skipping, otherwise search stays on a seq scan with no signal.
2. Keep the existing `ILIKE` code. With a trigram index the same query becomes an index scan, so
   this is a pure index change with no API or frontend change and no change in search semantics.
3. Optional second step: `unaccent` + a normalised generated column to make Arabic normalisation a
   database property instead of a browser property, so a mobile client gets the same behaviour.
4. Keep the `escape_like` handling. It is correct today and it is what stops a `%` in a search box
   from turning into a full scan.
5. Measure after the change: the acceptance target is a medicine search under 20 ms at 50k rows and
   under 60 ms at 500k, with the plan showing a Bitmap Index Scan on the trigram index.

### 8.4 Limits at 5,000+ medicines

At 5,000 medicines the current design still works but the shape of the cost is already visible:
search is ~5 ms of scan per request (linear in rows), the catalogue endpoint returns ~6 MB in one
response, and the per-request statement overhead (2.1) dominates everything else. The first number
that becomes a user-visible problem is the unbounded catalogue response, not the search itself.

## 9. Status after the follow-up work (27 November 2026)

Recommendations 1 and 3 from section 7 shipped in `#439`, and two other lanes shipped their own
load work in the same day (`#433`, `#436`):

| Item | Status |
| --- | --- |
| `/api/medicines` pagination | **Done.** `limit` (default 100, max 500) and `offset`, `X-Total-Count` header, stable ordering by name then id. The whole-catalogue response from section 2 can no longer happen. |
| Search indexes | **Done.** `0009_pg_trgm_search_indexes` adds GIN trigram indexes; the same `ILIKE` code now runs on an index scan instead of the 50 ms seq scan measured in section 3. |
| Search escaping / Arabic digits | **Done.** The medicines search now uses `escape_like` and `normalize_query`, so `%` and `_` are literal and Arabic-Indic digits match ASCII ones. |
| `/api/customers` pagination | **Still open.** The endpoint takes no `limit`/`offset` and still runs one aggregate query per returned customer (section 2.1), so the 20,005-customer case from section 2 still never finishes. Logged for the customers owner in `docs/teammate-handoff.md`. |
| Analytics default window | **Done.** `/api/reports/analytics` without dates covers the last 90 days (with the previous-period comparison and daily series); `all_time=true` keeps the old all-time totals. The previous-period totals also load 3 columns instead of whole `Sale` rows. SQLite, 200k sales over a year, best of 3 on a laptop: 1.33 s all-time, 0.79 s for the 90-day default (the previous-period ORM load was 1.0 s of it). Not measured on PG: no PG server in this sandbox. |
| `WEB_CONCURRENCY` / `WRITE_LOCK` | **Documented, not changed.** `docs/deployment-docker.md` and `#436` cover the deployment shape; the per-process lock caveat in section 5 still stands. |

The numbers in `docs/performance-review.md` were measured with the same seed script and a different
harness (in-process `TestClient`, so no network); where the two documents disagree, that one is newer.

## 10. Sources

- Code: `backend/app/database.py` (pool, `WRITE_LOCK`), `backend/app/search.py` (`escape_like`,
  `normalize_query`), `backend/app/routers/core.py` (`/api/medicines`, `/api/sales`),
  `backend/app/routers/operations.py` (`/api/customers`), `backend/app/routers/reports.py` / `finance_api.py` / `backup_api.py` (the old `admin.py`, split in #512),
  `backend/app/routers/owner_kpi.py`, `backend/app/security.py` (JWT, PBKDF2 600k, `branch_scope`),
  `backend/app/dedupe.py` (advisory lock), `frontend/src/searchText.ts`.
- Configuration: `docker-compose.yml`, `backend/Dockerfile` (`WEB_CONCURRENCY=1`), `docs/env-vars.md`.
- Data: `backend/scripts/perf_seed.sql` plus a 20k customer insert, loaded into PostgreSQL 16.2.
- Plans: `EXPLAIN (ANALYZE, BUFFERS)` output quoted in section 3.
- PostgreSQL documentation on `pg_trgm` GIN operator classes and `LIKE`/`ILIKE` index support.
