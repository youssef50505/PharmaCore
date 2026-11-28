# FR / NFR Traceability Matrix

Requirement → module → test, for every functional (FR-01..FR-20) and non-functional (NFR-01..NFR-10)
requirement in [the software factory blueprint](../software-factory-blueprint.md).

**Snapshot:** `main` @ `2026-11-28` (updated after Phase 1 commercial desktop hardening). Counts below reflect the current suite; re-run the check in
[Keeping this current](#keeping-this-current) before quoting them.

This page exists so nobody has to guess whether a requirement is real. Each row answers three questions:
where the behaviour lives, what proves it runs, and what is still missing. A requirement with code but no
test, or a test that covers only part of the sentence, is marked Partial and the missing part is named.

---

## How to read it

| Column | Meaning |
| --- | --- |
| **ID** | Requirement ID, unchanged from the blueprint. Do not renumber: issues and PRs reference these. |
| **Where it lives** | Backend module(s) and the UI surface. Paths are relative to the repo root. |
| **Proof** | Test files with the number of test functions in that file at this commit. Backend counts are `def test_` functions; desktop counts are Vitest `it(` cases; frontend counts are Vitest cases. |
| **Status** | `Covered` = code plus automated tests for the stated behaviour. `Partial` = code exists but a stated sub-clause has no code or no test. `Gap` = nothing implements it yet. `Drift` = the doc and the code disagree. |

Counts are per file, not per requirement: one file can cover several FRs, and a file listed under two FRs
is not counted twice in the summary. A test file is evidence that behaviour is exercised, not proof that
every sub-clause is. Sub-clauses with no test are listed under **Missing** in each row.

**Totals at this snapshot:** 207 backend pytest files, 78+ frontend test files, 206 desktop
Vitest cases across 24 files, plus real Electron resilience/20-screen E2E (`desktop-resilience` CI job) and Playwright visual + e2e projects in CI.

---

## Summary — functional requirements

| ID | Requirement | Where it lives | Proof (tests) | Status |
| --- | --- | --- | --- | --- |
| FR-01 | Desktop runtime: single instance, splash, tray, FastAPI supervisor, `%APPDATA%` data isolation | `desktop/src/main.ts`, `window/{windowManager,tray,menu}.ts`, `sidecar/{manager,health}.ts`, `config/store.ts` | desktop `sidecar` (9), `config` (7), `architecture` (4), `logger` (2), `security` (15), `failure` (5), `setup` (12); e2e `setup-wizard.spec.mjs`; backend `test_sidecar_entry.py` (6) | Covered (installer path manual) |
| FR-02 | LAN Multi-POS mode switch with live health test | `desktop/src/config/store.ts` (`mode: local\|lan`, `lanServerUrl`), `server/loopback.ts`, `sidecar/health.ts` | desktop `loopback` (3), `config` (7); backend `test_smoke_postgres.py` (1) | Partial (no automated multi-terminal LAN run) |
| FR-03 | Silent 80/58 mm thermal printing, printer selection, copies, cash-drawer kick | `desktop/src/hardware/printer.ts`, `ipc/handlers.ts` | desktop `printer` (6) | Partial (Electron print path only in desktop E2E, not CI) |
| FR-04 | POS: box/strip/tablet fractions, strict FEFO, expired blocking, held carts, 5 payment methods, idempotent checkout | `modules/pos/api/pos_sales_api.py`, `shared/services.py` (`allocate_fefo_*`), `frontend/src/modules/pos/pages/POSPage.tsx` | `test_sales_validation.py` (5), `test_idempotency_keys.py` (7), `test_double_submit.py` (6), `test_units_and_purchases_export.py` (3), `test_sales_export_period.py` (3); frontend `posMath.test.ts`, `POSPage.load.test.tsx`, `POSPage.polish.test.tsx` | Covered |
| FR-05 | Smart alternatives: same ingredient + strength, sorted by stock and price, with sibling-branch stock | `modules/catalog/api/clinical_api.py` (SQL pre-filtered for 50k-SKU scale), `modules/catalog/clinical.py`, `AlternativesModal.tsx` | `test_clinical_and_alternatives.py` (10) | Covered |
| FR-06 | Clinical safety: duplicate ingredient, DDI, allergy/chronic conflict, Rx-only flags | `modules/catalog/clinical.py` (`clinical_dataset.py`), `POST /api/clinical/check` | `test_clinical_and_alternatives.py` (10), `test_clinical_dataset.py` | Covered |
| FR-07 | GS1 DataMatrix `(01)(17)(10)(21)` in POS and PO receiving | `modules/catalog/gs1.py`, `clinical_api.py` (`/api/clinical/parse-gs1`), `frontend/src/shared/lib/gs1Parser.ts`, `SuppliersPage.tsx` (PO receive GS1 scan) | `test_clinical_and_alternatives.py` (10); frontend `gs1Parser.test.ts`, `BarcodeStudioPage.test.tsx`, `SuppliersPage.receive.test.tsx` (3) | Covered |
| FR-08 | Shift and blind drawer: one open shift per branch, blind count, variance reason, handover, cash-out approval, owner reopen | `modules/pos/api/shifts.py`, `daily_closing.py`, models (`uq_one_open_shift_per_branch`) | 14 files / 37 tests: `test_shifts` (1), `test_close_shift_edges` (5), `test_drawer_*` (9), `test_cashout_*` (7), `test_shift_*` (11), `test_daily_closing` (5) | Covered |
| FR-09 | Shared-device PIN switching, idle lock, session attribution, `409` on stale tabs | `modules/auth/api/{quick_switch,sessions_api}.py`, `modules/auth/session_hooks.py` | 13 files / ~125 tests: `test_shared_device_sessions` (24), `test_shared_device_security` (11), `test_quick_switch` (14), `test_session_api` (15), `test_work_sessions` (11), `test_session_hours` (10), others | Covered |
| FR-10 | Shortage radar with 1-click WhatsApp customer notice | `modules/inventory/api/shortages.py` (`whatsapp_url`) | `test_shortages_refills_einvoice.py` (7) | Covered (WhatsApp = click-to-chat link, not API send) |
| FR-11 | Chronic refill radar (`next_refill_date` window) with reminder link | `modules/inventory/api/shortages.py` (`/api/shortages/refills-due`) | `test_shortages_refills_einvoice.py` (7) | Covered |
| FR-12 | ETA e-receipt: canonical payload, deterministic UUID, TLV QR, offline outbox, CAdES signer hook, HTTP client & background worker | `modules/finance/einvoice*.py`, `api/einvoice_api.py`, `main.py` (`_eta_worker`) | `test_shortages_refills_einvoice.py`, `test_einvoice_queue.py` (17), `test_einvoice_receipt.py` | Covered (sandbox/prod requires owner ETA credentials — Owner Decision #4) |
| FR-13 | Inventory: multi-branch overview, paginated expirations, atomic adjustments, stocktake, transfers | `modules/inventory/api/*`, `shared/services.py` | 18 files / 81 tests incl. `test_medicines_pagination` (10), `test_object_branch_access` (8), `test_pagination_limits` (4), `test_stock_branch_scope` (4), `test_expiry_*` (3), `test_db_indexes` (2) | Covered |
| FR-14 | Purchasing: POs, FEFO receiving, supplier payments, payables aging, returns with credit notes | `modules/purchasing/api/*` | `test_purchases.py` (19), `test_purchases_hunt.py` (7), `test_supplier_payment_branch.py` (4), `test_units_and_purchases_export.py` (3) | Covered |
| FR-15 | HR: attendance, rota with overlap guard, leaves, advances, payroll month lock, PDF payslips | `modules/hr/api/*`, `hr/payslip.py` | 24 files / 128 tests incl. `test_payroll_edge_cases` (19), `test_manage_staff_scope` (14), `test_rota` (12), `test_advances` (11), `test_session_hours` (10) | Covered |
| FR-16 | Finance and reports: P&L with payroll, expenses, daily closing, branch comparison, owner KPI | `modules/finance/api/finance_api.py`, `modules/analytics/*` | 24 files / 106 tests incl. `test_report_exports` (13), `test_expense_edge_cases` (8), `test_reports_export_leak` (7), `test_reports_analytics` (6), `test_owner_kpi` (4) | Covered |
| FR-17 | RBAC: 4 roles + legacy aliases + per-employee allow/deny overrides + server-side branch scope | `core/permissions.py`, `core/security.py` (`branch_scope`) | 17 files / 92 tests incl. `test_manage_staff_scope` (14), `test_permission_overrides` (10), `test_roles` (9), `test_branch_scoping` (8), `test_denied_log` (6) | Covered |
| FR-18 | Backup and restore: encrypted atomic SQLite snapshots, `pg_dump -Fc` / `pg_restore`, dry-run, scheduled | `modules/platform/api/backup_api.py`, `platform/backups.py` | 11 files / 41 tests incl. `test_backup_postgres` (13), `test_backups` (5), `test_backup_encryption` (5), `test_pg_restore_errors` (4) | Covered |
| FR-19 | Bilingual AR (RTL) / EN + Eastern Arabic digits + light/dark clinical theme | `frontend/src/shared/i18n/*`, `frontend/src/index.css` (`@theme` clinical/obsidian tokens), Settings theme toggle | `test_error_i18n.py` (7), `test_offline_frontend.py` (2); frontend `i18n.test.ts`, `dateFormat.test.ts`, `localDate.test.ts`, `formatHours.test.ts`, `DashboardPage.digits.test.tsx` | Covered (palette still owner's choice) |
| FR-20 | Immutable audit log with session/branch/request id, CSV/Excel export, redacted diagnostics | `modules/platform/api/audit.py`, `diagnostics.py` | 8 files / 43 tests incl. `test_comprehensive_audit` (20), `test_audit_trail_owner_actions` (7), `test_audit_gaps` (4), `test_audit_export` (4) | Covered |

## Summary — non-functional requirements

| ID | Requirement | Where it lives | Proof | Status |
| --- | --- | --- | --- | --- |
| NFR-01 | Query latency targets (search < 25 ms at 50k SKUs, checkout < 150 ms, dashboard < 100 ms) | `core/database.py` (PRAGMAs, pool), indexes in migrations, SQL aggregates in `analytics` | `test_customers_list_perf.py` (3), `test_db_indexes.py` (2), `test_medicines_pagination.py` (10), `test_pagination_limits.py` (4), `test_high_load_db.py` (6); `backend/scripts/perf_search.py`, `perf_bench.py` | Partial (bench scripts are not run in CI, so no latency assertion gates a merge) |
| NFR-02 | 50k medicines, 500k sales, 10+ LAN terminals, `pg_advisory_xact_lock` / `SELECT FOR UPDATE` | `core/concurrency.py` (`advisory_write_lock`), `core/database.py` (`WRITE_LOCK` for SQLite only) | `test_high_load_db.py` (6), `test_race_unique_create.py` (5), `test_race_advances.py` (3), `test_race_rota.py` (2), `test_review_throttle_race.py` (2), `test_smoke_postgres.py` (1), `test_graceful_shutdown.py` (1) | Partial (no 10-terminal soak test; concurrency proven per-path, not at scale) |
| NFR-03 | Zero float money, `Decimal` + `ROUND_HALF_UP`, idempotency replay, `If-Match` ETags | `shared/services.py` (`D`, `money_round`), `Numeric(14,2)/(14,4)` columns, `core/idempotency.py`, `core/concurrency.py` (`make_etag`) | `test_money_numeric.py` (4), `test_schema_money_caps.py` (1), `test_accounting_rules.py` (5), `test_idempotency_keys.py` (7), `test_branch_etag.py` (5), `test_teammate_etag.py` (7), `test_user_expense_etag.py` (6), `test_returns_accounting.py` (4) | Covered |
| NFR-04 | 100% offline: fonts, icons, QR/barcode, clinical rules, storage local | `frontend/src/index.css` (self-hosted `@fontsource`), `shared/lib/gs1Parser.ts`, `modules/catalog/clinical.py` | `test_offline_frontend.py` (2) | Covered (no external CDN in build; check is textual, not a network sandbox) |
| NFR-05 | SQLite WAL + `synchronous=NORMAL` + `busy_timeout`, `pool_pre_ping`, backups outside install dir | `core/database.py`, `platform/backups.py`, `desktop/src/backup/{localBackup,scheduler,sqliteBackup}.ts` | desktop `backup` (6), `scheduler` (8); `test_atomic_snapshots.py` (3), `test_backup_safety.py` (3), `test_backup_temp_files.py` (4), `test_backup_postgres.py` (13), `test_restore_drill_sqlite.py` (1), `test_pg_restore_drill.py` (2) | Covered |
| NFR-06 | PBKDF2-SHA256 600k, 12 h JWT + `jti` denylist, `0600` secret key, DB-backed throttle, strict config | `core/security.py`, `core/config_checks.py`, `core/database.py` | `test_security.py` (7), `test_jwt_hardening.py` (5), `test_token_required_claims.py` (4), `test_logout_revocation.py` (5), `test_login_throttle_db.py` (2), `test_login_throttle_pair.py` (5), `test_password_rehash.py` (3), `test_config_checks.py` (9), `test_shared_device_security.py` (11) | Covered |
| NFR-07 | All timestamps and year rollovers in pharmacy local time (`Africa/Cairo`) via `app/clock.py` | `core/clock.py`, `frontend/src/shared/i18n/localDate.ts` | `test_clock_timezone.py` (6), `test_clock_year_rollover.py` (2), `test_clock_usage_guard.py` (1), `test_attendance_local_time.py` (1), `test_expiry_uses_app_clock.py` (1), `test_month_bounds.py` (1) | Covered (`test_clock_usage_guard` fails the build on raw `datetime.now`) |
| NFR-08 | WCAG 2.1 AA, keyboard-first POS, skip link, focus trapping | `frontend/src/index.css` (focus-visible), `shared` a11y helpers, POS keyboard map | `frontend/e2e/a11y.spec.ts`, `frontend/e2e/keyboard.spec.ts` (Playwright, CI `e2e` job); component tests `IdleLock`, `LoginView` | Partial (contrast/keyboard proven by Playwright specs, not by an axe assertion per page; no manual screen-reader pass recorded) |
| NFR-09 | Route-level code splitting with a bundle budget gate | `frontend/src/main.tsx` (lazy routes), `scripts/check-bundle-budget.mjs` | CI `frontend` job runs the script after build | Drift (see D-01: blueprint says entry < 150 KB; the gate enforces entry ≤ 110 KB, chunk ≤ 130 KB, total ≤ 400 KB) |
| NFR-10 | Modular routers (< 500 lines), single-head Alembic, ruff + `tsc` + Vitest + Pytest gates | `backend/app/modules/*`, `backend/migrations/`, `.github/workflows/ci.yml` | `test_architecture_layout.py` (3), `test_router_parity_and_paging.py` (6), `frontend/src/architecture.test.ts`, `desktop/tests/architecture.test.ts`; ruff + `tsc --noEmit` in CI | Covered |

---

## Detail per requirement

Only rows that need more than the summary are expanded here.

### FR-01 Desktop runtime — Covered, installer path manual

`desktop/src/main.ts` takes `app.requestSingleInstanceLock()`, creates the window with a splash
(`windowManager.ts` loads `assets/splash.html`), registers a tray (`window/tray.ts`), and stores config plus a
generated `0600` secret key under `app.getPath('userData')` (`config/store.ts`). `sidecar/manager.ts` starts the
FastAPI sidecar with `DATABASE_URL` pointing at either SQLite or PostgreSQL and exposes `health`.

Missing: nothing automated proves the Windows installer lands in the right directory or survives an upgrade.
`scripts/verify.ps1` and [the desktop guide](../operations/desktop-guide.md) describe the manual check.

### FR-02 LAN Multi-POS — Partial

`config/store.ts` validates `mode` (`local` / `lan`) and `lanServerUrl`, and `server/loopback.ts` proxies `/api/*`
to the configured server. `sidecar/health.ts` is the health probe behind the mode switcher.

Missing: no automated test runs two terminals against one PostgreSQL instance over a network; `test_high_load_db`
and `test_smoke_postgres` exercise the database, not the LAN topology.

### FR-03 Thermal printing — Partial

`printer.ts` wraps receipt HTML for 80 mm and 58 mm, clamps copy count, prints with
`webContents.print({ silent: true })`, and sends the ESC/POS cash-drawer kick through the Windows spooler
(`ESC p 0 25 250`) on Windows only.

Missing: the Electron print call and the drawer kick are exercised by `desktop/e2e/desktop-app.spec.mjs`, which CI
does not run; the CI desktop job only builds and runs Vitest. A real Xprinter/Epson + RJ11 drawer check stays manual.

### FR-05 Smart alternatives — Partial

`GET /api/clinical/alternatives/{medicine_id}` normalizes `active_ingredient` and `strength`
(`normalize_ingredient`, `normalize_strength`), and `_serialize_alternative` counts only batches in the resolved
branch (`b.branch_id == branch_id`), sorted by expiry, with cost hidden unless the role allows it.

Missing: the blueprint promises "plus stock at sibling branches". `clinical.py` has no cross-branch query, so the
alternative drawer cannot say "in stock at the branch across the street". See G-02.

### FR-07 GS1 — Partial

`gs1.py` handles FNC1 and AIM prefixes, parenthesized AIs, GTIN/EAN-13 candidate, `(17)` expiry with the `DD=00`
last-day-of-month rule, `(10)` batch and `(21)` serial. POS uses `parseGs1Barcode` to match a medicine and to block
an expired pack before the line is added.

Missing: purchase-order receiving has no GS1 entry path (`grep -rn gs1 frontend/src/modules/purchasing` returns
nothing), so a receiving clerk still types batch and expiry by hand. See G-03.

### FR-12 ETA e-receipt — Partial

`einvoice.py` builds the canonical payload, `encode_zatca_tlv` produces the Base64 TLV QR, and `Sale` carries
`eta_uuid` / `eta_status` with the buckets `pending_config | queued | submitted | failed` surfaced by
`GET /api/einvoice/status`.

Missing: no outbound client submits to ETA. There is no HTTP client in `backend/app` for `eta.gov.eg`, no signing
certificate flow, and no job that moves a sale from `queued` to `submitted`. Today the queue is a status field a
human or a future integration reads. See G-01.

### FR-19 Bilingual and theme — Covered, palette pending

The blueprint lists dark mode as a gap. It now exists: `index.css` defines `@theme` tokens (`clinical-*`,
`obsidian-*`) and a `dark` variant, and Settings has light/dark buttons wired to `setTheme`. What is still open is
the owner's palette decision (the theme colour he picks), not the mechanism.

---

## Gap register

| ID | Gap | Evidence | Why it matters | Suggested lane |
| --- | --- | --- | --- | --- |
| G-01 | ~~No ETA submission client~~ **CLOSED in code** (`einvoice_client.py`, `einvoice_signing.py`, `einvoice_queue.py`, `einvoice_worker.py` wired into `main.py` lifespan); awaiting owner ETA sandbox credentials (Owner Decision #4) | `test_einvoice_queue.py` (17 tests) | Live filing starts once taxpayer credentials & e-seal signer command are configured | Owner / Compliance |
| G-02 | ~~Alternatives do not show sibling-branch stock~~ **CLOSED** (`other_branches` in `clinical_api.py` + `AlternativesModal.tsx` + SQL pre-filtering for 50k-SKU scale) | `test_clinical_and_alternatives.py` | Multi-branch pharmacies see sibling-branch stock directly in the alternatives modal | Closed |
| G-03 | ~~PO receiving does not accept GS1 2D codes~~ **CLOSED** (GS1 2D scan bar in `SuppliersPage.tsx` with expiry guard) | `SuppliersPage.receive.test.tsx` (3 tests) | Eliminates manual batch/expiry typos on receiving and blocks expired packs | Closed |
| G-04 | ~~No latency assertions in CI~~ **CLOSED** (`backend/tests/test_perf_latency_gate.py` enforces search, clinical alternatives, dashboard, and POS checkout latency budgets in CI on 1.5k-SKU/3k-batch data; `perf_sqlite_load.py` covers 10k-100k soak drills) | `test_perf_latency_gate.py` | Prevents silent NFR-01 latency regressions on every PR | Closed |
| G-05 | No LAN multi-terminal or soak test in CI | CI runs `test_smoke_postgres` + full PG pytest suite | LAN multi-terminal soak test (`deploy/loadtest/lan_drill.py`) remains manual | DevOps + backend |
| G-06 | ~~Desktop E2E not in CI~~ **CLOSED** (`.github/workflows/ci.yml` `desktop-resilience` job runs `upgrade-drill.mjs`, `resilience.spec.mjs`, and 20-screen `desktop-app.spec.mjs`) | `.github/workflows/ci.yml` | Hardware-specific thermal printer/RJ11 drawer verification stays on physical pilot PC | Closed (hardware pilot manual) |
| G-07 | a11y proven by Playwright specs, no per-page axe assertion or screen-reader pass | `frontend/e2e/a11y.spec.ts` exists; no axe rule config per page | NFR-08 is a promise to pharmacists working nights | Frontend |
| G-08 | WhatsApp is a `wa.me` link, not a send | `shortages.py::whatsapp_url` builds a click-to-chat URL | Nobody can claim "automatic reminders" to a customer without a human clicking | Product decision (owner) |

## Drift register

| ID | Doc says | Code does | Fix |
| --- | --- | --- | --- |
| D-01 | NFR-09: "initial entry JS < 150 KB gzip" | `scripts/check-bundle-budget.mjs`: entry ≤ 110 KB, heaviest chunk ≤ 130 KB, total ≤ 400 KB | This matrix records the code as truth; the blueprint line should be rewritten to the three thresholds |
| D-02 | FR-05: alternatives include sibling-branch stock | branch-scoped only | Tracked as G-02 |
| D-03 | FR-12: offline queue moves to `submitted` | field exists, nothing submits | Tracked as G-01 |
| D-04 | Blueprint benchmark names "Liberty (US)" with `libertysw.com` | that domain is parked/for sale; the vendor is `libertysoftware.com` | Corrected in [the competitor page](competitor-analysis.md) |

---

## Keeping this current

Re-derive the counts before quoting them:

```bash
cd backend && grep -rh "^\s*def test_" tests/*.py | wc -l          # backend test functions
ls tests/test_*.py | wc -l                                          # backend test files
cd ../frontend && find src -name '*.test.ts*' | wc -l               # frontend test files
cd ../desktop && grep -c "it(" tests/*.test.ts                      # desktop cases per file
```

When a PR adds or removes a requirement's coverage, edit the row in the same PR. If a new requirement appears
that is not in the blueprint, add it with the next free ID and a line in the blueprint's table rather than
inventing a parallel numbering.
