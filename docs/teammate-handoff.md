# Teammate handoff (found in the first-time owner walk on a fresh Postgres DB)

Items in other lanes. Nothing here was changed in code.

## 1. Medicines page: empty pharmacy looks like a search miss
- `frontend/src/pages/MedicinesPage.tsx:463` shows "لا توجد أدوية مطابقة للبحث" even when the pharmacy has zero medicines and no filter is set.
- Suggested fix: when there is no search text, no filter and the list is empty, show "لسه مفيش أدوية. ضيف أول دوا أو استورد ملف CSV" (EN: "No medicines yet. Add your first one or import a CSV.") with the Add and CSV import buttons. Keep the current text for a real search miss.

## 2. First invoice is INV-<year>-1061
- `backend/app/routers/core.py:1090`: `next_sequence_number(db, "invoice", start_at=1060)`. The 1060 matches the demo data. A real new pharmacy gets 1061 as its first invoice, which looks odd and reveals the demo offset.
- `backend/app/services.py:56`: the counter starts at `start_at` and then adds 1.
- Suggested fix: use `start_at=1060` only when demo data is on (`seed_mod._demo_enabled()` or invoices already exist), else `start_at=0` so the first number is 1. Existing databases keep their counter row, so nothing changes for them.

## 3. `POST /api/users` without `branch_id` returns 400
- The UI always sends `branch_id`, so only API callers hit it. Suggested fix: default to the creator's branch when the pharmacy has one branch. Low priority.

## 4. Sales are accepted with no open shift, so they miss every shift closing (bigger, POS/shifts owners)
- Reproduced on fresh Postgres: with no open shift, an assistant posted `POST /api/sales` and got INV-2026-1064. Shift figures (`GET /api/shifts/current`, close, handover) come from the shift time window, so a sale outside any shift is in no drawer count and no daily closing. The cash is real but nobody counts it.
- The POS page shows no "no open shift" warning (nothing found by searching `frontend/src` for it).
- Suggested fix, owner's choice: (a) POS shows a clear banner "مفيش شيفت مفتوح" with an Open shift button, or (b) the server rejects cash sales without an open shift in that branch (409 `no_open_shift`), or (c) both. (a) is safe and small.

## 5. Stale error text when opening a shift
- `backend/app/routers/shifts.py:253` says only the owner, shift manager or pharmacist opens a shift, but `close_shift`/open is allowed for every working role since #120 (`backend/app/permissions.py:75`). The message is only reached when an owner override denies it, so say "you do not have permission to open a shift" instead.

## 6. Who refunded is only in the audit log (POS-core, low priority)
- Found in the sale attribution check (read-only, nothing changed). `POST /api/sales/{id}/refund` (`backend/app/routers/core.py:1369`) flips `Sale.status` with a Core `UPDATE`. The Sale row keeps the seller's `cashier_id` and `session_id` (correct), but nothing on the row says who refunded, when, or under which session. That lives in the `SALE_REFUNDED` audit row (stamped with the refunder's session) and in the `refund` stock movements.
- Everything that reports refunds per person (`by_person` in drawer figures) already reads the audit row, so numbers are right. If a report ever needs the refund on the invoice itself, add nullable `refunded_by`, `refunded_at`, `refunded_session_id` to `Sale` and set them in the same transaction. This touches the Sale model and the refund endpoint, so it belongs to the POS owner.

## 7. No invoice edit path exists
- Sales are never edited after creation: the only change to a sale is the refund above. So there is nothing to attribute for "edited invoices". If an edit endpoint is added later, it must call `log_audit` with the active user (attribution stamps `session_id` on audit rows automatically) and must not change `cashier_id` or `session_id`.

## 8. Models with `created_by` but no `session_id`
- `PurchaseOrder`, `SupplierCreditNote`, `StockTransfer`, `EmployeeAdvance`, `PayrollBonus`, `Leave`, `RotaEntry` record the user but not the session. Each of them writes an audit row (`PO_CREATED`, `SUPPLIER_RETURN`, `STOCK_TRANSFER`, `ADVANCE_CREATED`, `PAYROLL_BONUS_SET`, ...) and their stock movements are stamped, so the session can be found through the audit log today. Adding a column is only worth it if an owner report needs it on the row itself.
- The audit filter group `money` covers `EXPENSE_`, `SUPPLIER_PAYMENT`, `PO_` only, so `SUPPLIER_RETURN`, `ADVANCE_` and `PAYROLL_BONUS` do not show under it (they show under "All activity"). Small change in `backend/app/routers/admin.py` `AUDIT_GROUPS` if the owner wants them there.


# Performance findings (large-volume pass, medicines/stock/POS lanes)

Measured on a scratch SQLite seeded with 5,000 medicines / 7,500 batches / 20,000 sales / 30,000 sale items (in-process calls, min of 3 runs). Dashboard and profit-loss were fixed in the same pass (PR #268); the items below are in the medicines/stock/POS/customers lanes, so they are reported here, not changed.

## 9. `GET /api/medicines` returns the whole catalog: 711 ms, 5.9 MB at 5k medicines
- `backend/app/routers/core.py` `list_medicines`: no `limit`/`offset`; it joinedloads every batch and serializes every medicine (`serialize_medicine` does per-row Decimal margin math). Grows linearly forever.
- Suggested fix: add pagination (limit default ~100, max 500, plus offset or cursor), and compute low-stock in SQL instead of filtering after serialization. The Medicines page will also need "load more" or paging.

## 10. `GET /api/sales` has a limit but no offset: older sales are unreachable
- Fast at 20k rows (9 ms, limit=60), but without an offset/cursor the UI can never page past the 200 most recent.
- Suggested fix: add `offset` (or `before_id` cursor, which indexes better) to `list_sales`.

## 11. `GET /api/inventory/overview`: 637 ms, 3.4 MB at 7.5k batches
- Returns every batch with medicine details, unpaginated. Suggested fix: paginate like #9, or aggregate per medicine server-side for the default view.

## 12. `GET /api/expirations`: 387 ms, 2.7 MB
- Same unpaginated shape. Suggested fix: paginate, and push the days-left window filtering into the query.

## 13. Index added on `sale_items.medicine_id` (already done in PR #268)
- It was the only foreign key on a hot join path without an index (product movement, best sellers, medicine sales history all join through it). Fresh databases get it from `models.py`; existing databases need `CREATE INDEX IF NOT EXISTS ix_sale_items_medicine_id ON sale_items (medicine_id);` once, or an alembic migration if the team starts versioning migrations.

# Onboarding / empty-state findings (fresh pharmacy walk, Arabic UI)

From the first-customer onboarding pass: a scratch DB with demo data off, walked in the Arabic UI. Code in the owner areas was fixed in PR (login page demo tiles, Arabic default); the items below are in the medicines/stock/POS/customers lanes, so they are reported, not changed.

## 14. Customers page renders a blank white area when there are no customers
- `frontend/src/pages/CustomersPage.tsx`: with zero customers the page shows only the toolbar (عميل جديد + بحث) and an empty white canvas — no "لسه مفيش عملاء" message at all (verified with a 5s wait, not a loading lag).
- Suggested fix: an empty state like the medicines one once #1 lands: "لسه مفيش عملاء. ضيف أول عميل من زرار «عميل جديد»." Walk-in sales don't need a customer, so keep it informational.

## 15. English leftovers in the Arabic UI (small copy)
- `frontend/src/pages/MedicinesPage.tsx`: the category filter dropdown shows "All" instead of "كل الفئات" (see also #1 for the empty-state copy).
- `frontend/src/pages/EmployeesPage.tsx`: the shift/rota label renders "Full Day (09:00 - 18:00)" in English on the employee row.

# Performance findings at 50k medicines / 200k sales (PostgreSQL)

Full table in docs/performance-review.md. Both items are in the medicines/stock code, so reported, not changed.

## 16. Dashboard and product-movement load every active medicine as an ORM object
- `core.py` `_dashboard_data` (`db.query(Medicine).filter(is_active).all()`) and `/api/reports/product-movement` build per-medicine stats in Python. At 50k medicines the dashboard takes about 1.2 s and product-movement 1.4 s, most of it hydrating Medicine rows (database time is 0.4 s and 0.35 s).
- Suggested fix: compute total medicines, low-stock and near-expiry counts in SQL from the batch aggregate joined to `medicines.min_stock`, and fetch only the few rows the response lists. The owner digest already does this for its low-stock count (see `_low_stock_count` in `owner_kpi.py`).

## 17. `GET /api/medicines` and `GET /api/expirations` are unpaginated: 8.3 s / 62 MB and 5.2 s / 35 MB at 50k medicines
- Same family as #9 and #12, now measured at a large catalog. A pharmacy with 50k SKUs would wait 8 seconds for the medicines page and download 62 MB.
- Suggested fix: server-side `limit`/`offset` (or cursor) plus search and filters in the query.

# Branch scoping audit (branch 1 staff against branch 2 data)

The router-level `branch_scope` guard only checks a `branch_id` in the query string or JSON body. Anything addressed by id in the URL needs its own check on the object's branch. In the owner areas I fixed this (PR for this audit; helper `in_own_branch` in `security.py`). These are in the POS/stock code, so reported, not changed. All three reproduced on the demo data with the seeded branch-1 pharmacist:

## 18. `POST /api/sales/{sale_id}/refund` refunds another branch's sale (HIGH)
- A branch-1 pharmacist refunded sale 8, which belongs to branch 2 (200 OK). It flips the sale to refunded and puts stock back into branch 2.
- Fix: after loading the sale, `if not in_own_branch(current_user, sale.branch_id): raise 404`. Do it before the compare-and-swap UPDATE (add `Sale.branch_id == ...` to the WHERE for non-owners).

## 19. `POST /api/expirations/{batch_id}/action` disposes or returns another branch's batch (HIGH)
- A branch-1 pharmacist disposed branch 2's batch (18 units zeroed, loss recorded). `handle_expired_batch` in `operations.py` loads the batch by id with no branch check.
- Fix: same `in_own_branch(current_user, batch.branch_id)` check right after the batch is loaded (404).

## 20. `GET /api/sales/{sale_id}/receipt/pdf` prints any branch's receipt
- Any logged-in user gets the PDF of any sale by id (customer name, phone, address, items). Fix: same check, 404.

## 21. Not probed (no branch-2 data in the demo seed to test against)
- `POST /api/purchases/{po_id}/receive` and `/cancel`, `PUT /api/medicines/{id}` (medicines are global by design), `/api/suppliers/*` (global), customers (global). Worth a look when the POS/stock lane next touches them: purchase orders carry a `branch_id`, so receive/cancel should use the same check.

# Timezone change (Africa/Cairo): lines left for the teammate areas

The new `app/clock.py` (`clock.now()`, `clock.today()`, zone from `PHARMACORE_TZ`, default Africa/Cairo) replaced `datetime.now()` / `date.today()` everywhere except the teammate areas below. On a UTC server these still use the server date, which is wrong between 00:00 and 02:00 Cairo time (03:00 in summer). Please switch them to `clock.today()` / `clock.now()` in your own PRs:

## 22. Medicines, stock, POS, expirations still on `date.today()` / `datetime.now()`
- `routers/core.py`: `set_medicine_image` (image cache-buster), `create_medicine` (default expiry, batch status, batch number, manufacture date), `add_medicine_batch` (expired vs active), `create_sale` (`INV-<year>` number, non-expired batch filter).
- `routers/operations.py`: `inventory_overview`, `adjust_inventory`, `list_expirations`, `handle_expired_batch`, `return_to_supplier`.
- `routers/admin.py`: `expiry_by_branch`, `create_stock_transfer`.
- `services.py`: `serialize_medicine`, `allocate_fefo_batches`, `allocate_fefo_tablets`, `atomic_deduct_batch` (batch expiry comparisons).
- The model defaults (`created_at`, `order_date`, ...) already go through `clock`, so rows written by these areas get Cairo timestamps; only the date comparisons above are affected.
- Frontend: `MedicinesPage.tsx` and `SuppliersPage.tsx` build default expiry dates from `new Date().toISOString()` (UTC date). Use `localIsoDate()` from `src/localDate.ts`.
## Authorization findings in teammate areas (auth bug hunt, read-only, not fixed)

Probe: every route called with each role (admin, shift_manager, pharmacist, assistant, delivery, inventory_manager). The `delivery` role has pages only dashboard and hours, but these endpoints answer 200 for it (they only check "logged in"):

- Suppliers: GET /api/suppliers, /api/suppliers/{id}/payments, /statement, /price-history; GET /api/purchases (money owed, prices).
- Customers: GET /api/customers, GET /api/customers/{id}/purchases, and **PUT /api/customers/{id}** (a write).
- Stock: GET /api/inventory/overview, GET /api/expirations, GET /api/medicines/export/csv, GET /api/medicines/{id}/history.
- POS: GET /api/sales/{id}/receipt/pdf (any receipt by id, any role; check branch scope too).

Suggested fix: `require_roles([...])` matching ROLE_PAGES (delivery gets none of these). `GET /api/medicines/{id}/image` is public on purpose (img tags).


## Test files I had to update in #259 (4-role migration)

These files were written for the old 7 roles and broke when retired roles started returning 400 "Unknown role". I changed only the role names/expectations, no logic:

- `backend/tests/test_audit_trail_owner_actions.py`: `role="inventory_manager"` PUTs became `role="assistant"` (and the "pharmacist -> inventory_manager" assertion became "pharmacist -> assistant").
- `backend/tests/test_data_protection.py`: the no-op PUT on user `inventory` now sends `role="pharmacist"` (the seeded user's post-migration role) instead of `inventory_manager`.

- `backend/tests/test_authz_hunt.py` (`test_alert_scan_is_for_roles_that_handle_stock`): dropped the retired `shift_manager` / `inventory_manager` rows; scan is allowed for `pharmacist` (and admin), 403 for assistant/delivery.

If the roles change again, these spots assume the current 4 roles.

POST /api/notifications/scan was open to any logged-in user; fixed in #373 (`require_roles(["admin", "pharmacist", "inventory_manager"])`).

## Hard-coded "admin" role checks (for the owner-role migration)

`role == "admin"` / `!= "admin"` (44 spots) must also accept "owner" (use `is_owner`). Files and lines (as of this commit):
permissions.py 123,126; go_live.py 123,138; routers/leaves.py 56,92,127; session_hours.py 26,90,107,155; shifts.py 43,349,427,488,493,555,647; attendance_report.py 101,135,139,247-250; sessions_api.py 147,173 (plus MANAGER_ROLES tuple); admin.py 338,360,363,364,374,479,481,560,561,689,788,1685,1844; quick_switch.py 63,108,125,126. Also `User.role == "admin"` counts in admin.py (last-owner guard) and the `require_roles(["admin"])` lists.

## Western digits still showing in the Arabic UI (POS, customers, inventory, medicines lanes)

From lane F's a11y sweep. These pages format numbers and dates with the browser default, so an Arabic user sees
`1,234` and `27/11/2026` instead of `١٬٢٣٤` and `٢٧‏/١١`. Everywhere else in the app already uses the helpers in
`frontend/src/i18n.ts`, and none of these four pages imports them yet:

- `formatNum(value, lang, maxFractionDigits = 0)` - counts, quantities, amounts without currency
- `formatPct(value, lang, withSign = false)` - percents (Arabic: `١٪`, left-to-right isolated)
- `formatDate(value, lang, withTime = false)` - dates and date+time
- `formatEGP(value, lang)` - money (the pages already call a `money()` wrapper around this)

Each spot is a one-line change, so it fits the next a11y pass in those lanes. Line numbers are from `main` at
f2f8e1b; if they have moved, search for the snippet in the third column.

| File:line | Current | Replace with |
| --- | --- | --- |
| `POSPage.tsx:1089` (invoice history date) | `new Date(s.created_at).toLocaleString()` | `formatDate(s.created_at, lang, true)` |
| `POSPage.tsx:1159` (receipt date) | `new Date(receiptSale.created_at).toLocaleString()` | `formatDate(receiptSale.created_at, lang, true)` |
| `POSPage.tsx:654` (held carts time) | `new Date(h.at).toLocaleTimeString()` | `formatDate(h.at, lang, true)` |
| `POSPage.tsx:968` (max discount label) | `{cap}%` | `formatPct(cap, lang)` |
| `POSPage.tsx:982` (over-limit message) | `` `الخصم ${discountPct.toFixed(1)}% أعلى من المسموح (${cap}%)` `` and the English twin | build both with `formatPct(discountPct, lang)` and `formatPct(cap, lang)` |
| `POSPage.tsx:1051` (wallet fee label) | the `L('رسوم المحفظة (${WALLET_FEE_PCT}%)', ...)` string | `formatPct(WALLET_FEE_PCT, lang)` inside both the Arabic and English string |
| `CustomersPage.tsx:173` (purchase date) | `new Date(p.created_at).toLocaleString()` | `formatDate(p.created_at, lang, true)` |
| `InventoryPage.tsx:90` (total active units) | `(val.total_active_units \|\| 0).toLocaleString()` | `formatNum(val.total_active_units, lang)` |
| `InventoryPage.tsx:359` (movement date) | `new Date(mv.created_at).toLocaleString()` | `formatDate(mv.created_at, lang, true)` |
| `MedicinesPage.tsx:378` (margin percent) | `{m.margin_percent}%` | `formatPct(m.margin_percent, lang)` |
| `MedicinesPage.tsx:723` (movement date) | `new Date(mv.created_at).toLocaleString()` | `formatDate(mv.created_at, lang, true)` |

Not part of the list: number inputs (for example the per-line discount percent field at `POSPage.tsx:932`) keep
Western digits on purpose - the browser renders input values itself, and the user types them.

Import line for each file: `import { formatDate, formatNum, formatPct } from '../i18n';` (only the ones used).

# API contract pass findings (medicines/stock/customers lanes)

From the API contract audit (frontend calls vs backend endpoints). The wildcard-search and unpaginated-list findings overlap the search review below; keeping only what it does not cover.

## A. `GET /api/customers` runs one stats query per customer (N+1)
- `backend/app/routers/operations.py:1232` runs a `count/sum(Sale)` query inside the per-customer loop and returns the full list with no limit.
- Suggested fix: one grouped query (`GROUP BY customer_id`) joined onto the customer list, plus a limit if the list can grow.

## B. Measured response size for the unpaginated medicines list
- 20 demo medicines = 29.9 KB per `/api/medicines` call (~1.5 KB per medicine with batches joined). At 5,000 medicines that is ~7.5 MB on every MedicinesPage/POS load.

## Search in medicines, customers and POS (found in the search review; the server-side items below are fixed in the pagination + pg_trgm PR)
Evidence and sources: `docs/search-review.md`. Shared helpers now exist: `backend/app/search.py` (`normalize_query`, `escape_like`) and `frontend/src/searchText.ts` (`matchesSearch`).
- ✅ FIXED (escape). `GET /api/medicines` and `GET /api/customers`: `search` went into `ILIKE '%...%'` unescaped, so `%` and `_` typed by a person are wildcards ("50%" matches everything starting with 50). Use `escape_like(normalize_query(search))` with `escape="\\"`.
- ✅ FIXED (digits, via `normalize_query`; still open: phone numbers stored with spaces or `+20`). Same endpoints: there was no Arabic-Indic digit handling, so a barcode or phone typed as ٠١٠١٢٣ finds nothing. `normalize_query` fixes the query side. Phone numbers stored with spaces or `+20` also do not match a plain digit query.
- Same endpoints: no Arabic letter folding, so "ايبوبروفين" does not find "إيبوبروفين". Needs either a normalized search column (migration) or client-side matching with `matchesSearch`.
- ✅ FIXED. `list_medicines` now pages: `limit` (default 100, max 500) and `offset`, ordered by name then id, total in the `X-Total-Count` header. Medicines page has "عرض المزيد"; POS, branches, suppliers and barcode pages read all pages through `fetchAllMedicines` (`frontend/src/api.ts`). pg_trgm indexes: migration 0009, see `docs/performance-review.md`.
- `POSPage.tsx:316` (`filteredMeds`) and `:333` (`custMatches`): client-side `toLowerCase().includes()` on the full list, so the same Arabic folding gap applies, and `m.barcode.includes(q)` does not accept Arabic-Indic digits. Replace with `matchesSearch(...)` per field. A stale-response race does not exist there (filter is local), but the medicine and customer lists are only as fresh as the last load.
- `CustomersPage.tsx` / `MedicinesPage.tsx` `search` state: not checked for stale responses when it triggers a server call. If it does, use the same load-counter pattern as `SecurityBackupPage.tsx` (`loadSeq`).

## Realtime and freshness findings (not changed, need a decision)
- No optimistic locking anywhere: two people editing the same record (branch, employee, expense, medicine) means the last save silently wins. A fix needs a version or `updated_at` column and an `If-Match` style check, so it is a stored-data change. Not done.
- Dashboard, Inventory and Customers pages load once on open and never refetch after another user's change; only the bell badge is now refreshed (focus and every 60 s). Those pages belong to teammate areas (inventory, customers) or are large; a shared "refetch on focus" hook would fix them.

## Drawer and refund hooks in POS core (done by lane C, #388)
- `core.py` `refund_sale` (`POST /api/sales/{id}/refund`): added one check at the top, staff (not owner) get 404 for a sale outside their branch, using `in_own_branch`. Before, the router branch guard could not see the sale id in the path, so a pharmacist of one branch could refund another branch's invoice. Nothing else in the POS refund changed.
## Network resilience in teammate pages (found in the effect-cleanup and double-submit audit, nothing changed)

Shared fix already on main: `apiRequest` times out, passes caller aborts through, and `useSubmitGuard` (`frontend/src/useSubmitGuard.ts`) blocks double submits. See `docs/network-resilience.md`.

- MedicinesPage (7 writes), InventoryPage (2), CustomersPage (1), ExpirationsPage (1): no submit guard and no busy state. A double click on a save button sends the write twice (same bug I reproduced in a real browser on the supplier payment and the branch stock transfer: 2 POSTs). Wrap the handlers: `const guard = useSubmitGuard(); const save = (e) => { e.preventDefault(); return guard(async () => { ... }); };`
- Their single `useEffect` loads have no cleanup, so a slow older answer can overwrite a newer search/filter result. Pattern: `const ctl = new AbortController(); apiRequest(url, { signal: ctl.signal })...; return () => ctl.abort();` and ignore `AbortError` in the catch.
- POSPage already has 8 guard/busy markers and one cleanup out of 9 effects: worth a look at the others, owner of POS to decide.

## Date logic findings (reports audit)

- `new Date().toISOString().slice(0, 10)` (or `.slice(0, 7)`) gives the UTC day. In Egypt (UTC+2, UTC+3 in summer time) it returns yesterday between 00:00 and 02:00/03:00, and the previous month on the 1st. Use `localIsoDate()` / `localIsoMonth()` from `frontend/src/localDate.ts`. FIXED on the Reports, Advances, Employees, Hours, Medicines and Suppliers pages (guarded by `localDate.test.ts`).
- Analytics `most_sold` / `least_sold` / category `units` add `SaleItem.quantity` across units, so a tablet sale counts like a whole box. Ranking is skewed toward loose-tablet products. Needs a decision on the unit shown (boxes plus loose tablets, as the product movement card does).

## Medicines CSV import: 500 errors and bad values (FIXED, owner opened this area)
Fixed in `import_medicines_csv`: duplicate barcodes in the file give a 400 naming both rows, non-finite or huge prices give a 400 with the row, existing barcodes are looked up in batches of 500, and the upload is read in 256 KB chunks with a hard 5 MB cap. Tests: `backend/tests/test_medicines_csv_import.py`. The list below is the original finding.
`POST /api/medicines/import/csv` in `backend/app/routers/core.py` (`import_medicines_csv`). Reproduced on a fresh sqlite DB with the owner token:
- Same barcode twice in one file: the lookup `db.query(Medicine).filter(barcode == ...)` does not see the first row (the session has autoflush off), so both rows are added and the commit raises `IntegrityError`. The client gets an unhandled 500 and nothing is imported. Fix: remember barcodes already seen in the file (dict barcode -> Medicine) and update that object, or `db.flush()` after each add.
- `purchase_price` = `nan`: `float("nan")` passes the `< 0` check, then the commit fails with a NOT NULL `IntegrityError` (500). Fix: reject with `math.isfinite`.
- `selling_price` = `inf`: accepted, returns 200 and stores infinity. Same `math.isfinite` fix.
- One query per row (`.first()` inside the loop): a 5 MB file is tens of thousands of queries. Fix: load existing barcodes once with `WHERE barcode IN (...)`.
- The size check runs after `await file.read()`, so the whole upload is in memory before the 5 MB check. Low risk behind a proxy limit, but a streaming read with a cap is safer.
- Updating an existing medicine skips `strip()` on `name_ar` / `active_ingredient` fallbacks only when the cell is empty; fine. Errors give a row number, which is good; keep that.

## Found by the backup/upload review (teammate area: medicines CSV import, `POST /api/medicines/import/csv`)
- The upload is read fully (`await file.read()`) before the 5 MB check, so a huge body is held in memory first. Read in chunks or cap with a Content-Length/body limit (Caddy already caps /api at 20 MB).
- `float()` accepts `nan` and `inf`, and they pass the `< 0` checks, so a CSV can store a NaN or infinite price. Reject non-finite values.
- No file-type check beyond UTF-8 decoding; fine for CSV, but there is no row-count cap.

Also in my lane, not fixed (low risk): POST /api/notifications/scan can be run by any logged-in user.


# Money columns still FLOAT (medicines, stock, POS, customers lanes)

`0011_money_numeric` converted the employee/finance money columns to NUMERIC. These stay `Float` because they belong to other lanes. Owner approved Float to Numeric for all money (so this is wanted, only the owner of these tables should do it).

How to convert them: in `backend/app/models.py` change `Column(Float, ...)` to `Column(Money, ...)` (2 decimals) or `Column(Price, ...)` (4 decimals, per-unit price or cost); add the `(table, column, scale)` rows to a new revision modelled on `migrations/versions/0011_money_numeric.py`; rehearse with `scripts/money_totals.py` before and after (totals must match), on SQLite and PostgreSQL, with a backup first. `asdecimal=False` keeps Python floats, so routers and the API do not change.

| Table | Columns | Suggested type |
|---|---|---|
| medicines | purchase_price, selling_price | Price (14,4) |
| medicine_batches | purchase_price, selling_price | Price (14,4) |
| stock_movements | unit_cost | Price (14,4) |
| purchase_order_items | unit_cost | Price (14,4) |
| customers | debt_balance | Money (14,2) |
| sales | wallet_fee, subtotal, discount_amount, tax_amount, total_amount, total_cost, amount_paid, change_amount | Money (14,2) |
| sale_items | unit_price, unit_cost | Price (14,4) |
| sale_items | discount_amount, line_total | Money (14,2) |
| sale_returns | refund_amount | Money (14,2) |
| sale_return_items | unit_price | Price (14,4) |
| sale_return_items | amount | Money (14,2) |

Note for the migration: `PRAGMA foreign_keys=OFF` for SQLite table rebuilds is already handled in `migrations/env.py`, and `env.py` now commits (before, the version row was not saved).

## N+1 in the customer list (customers area, traced 27 Nov) — FIXED
- `GET /api/customers` (`app/routers/operations.py`, the loop that serializes each customer) runs `SELECT count(sales.id), coalesce(sum(sales.total_amount), 0.0) WHERE customer_id = ?` once per returned customer. Statement count grows with the number of rows, not with a page size.
- Measured: one customer returned = 1 aggregate statement; 20,005 customers with no search term = the request never finished in 110 s on PostgreSQL 16.2 (see `docs/database-load-and-search.md`).
- FIXED (perf/customers-list PR): one grouped query per 500 customers, optional `limit` (1-1000) and `offset`, stable order (name, id). Without `limit` the whole list still returns, so the POS picker (which filters client side) is unchanged. Measured on PG 16.2 with perf_seed.sql plus 5,000 customers: before did not finish in 60 s (killed), after 0.4 s and 14 statements for all 5,005 rows, 4 statements for a page.
- Correction for whoever reads the first version of `docs/database-load-and-search.md`: the "68 duplicate aggregate statements on `/api/sales`" line was a measurement artifact (an earlier load test still had requests in flight in the same log window). A clean trace shows `/api/sales` has no such loop. The doc is corrected in the same PR that added this note.

## Fixed with owner approval (frontend double-submit and stale responses)
Owner opened teammate areas (WhatsApp, Nov 27 09:32). Same helpers as elsewhere: `useSubmitGuard` (one write at a time), `useAbortSignal` (stale list answers dropped).
- Medicines (#422): save, add batch, deactivate, CSV import, photo delete guarded.
- Inventory: stock adjustment and stocktake guarded (a double click used to post the adjustment twice); overview load aborts when the branch changes.
- Customers: add customer guarded; search answers no longer arrive out of order; load and history errors show a message instead of an unhandled rejection.
- Still open: Expirations actions, POS partial guards.
