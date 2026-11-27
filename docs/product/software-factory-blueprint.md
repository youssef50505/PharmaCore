# PharmaCore — Software Factory Blueprint & Commercial Desktop Architecture
# المخطط الهندسي الشامل ومواصفات المنتج التجاري (FR / NFR / Market Benchmark)

**Target Release:** PharmaCore Commercial Desktop v2.0 (Electron 35 + FastAPI + PostgreSQL 16 / SQLite WAL)  
**Target Market:** Egypt & MENA Community Pharmacies & Multi-Branch Chains (1 to 20+ branches, 1 to 15+ POS terminals per branch)

---

## 1. Deep Audit of Current Foundation (تقييم البنية الحالية)

PharmaCore already possesses an unusually strong engineering baseline compared to typical regional pharmacy ERPs:
- **Database Schema (`backend/app/models.py`)**: 39 tables with strict foreign keys, `Numeric(14,2)` (`Money`) and `Numeric(14,4)` (`Price`) columns (`0011`/`0012` migrations) preventing floating-point rounding drift, partial unique index (`uq_one_open_shift_per_branch`), and PostgreSQL `pg_trgm` GIN indexes (`0009`).
- **Backend API (`backend/app/routers/`)**: 26 router modules, 157 routes, centralized `permissions.py` (4 stored roles + 3 legacy aliases + per-user allow/deny overrides), `branch_scope` isolation middleware, `IdempotencyMiddleware`, `SessionAttributionMiddleware` (`X-Active-User-Id` + `session_id` auto-stamping), PBKDF2-SHA256 (600k iterations) + DB-backed login throttling + token revocation denylist (`revoked_tokens`).
- **Frontend (`frontend/src/`)**: React 19 + TypeScript 7 + Vite 8 + Tailwind CSS 4, self-hosted Cairo & Plus Jakarta Sans fonts (works 100% offline), bilingual RTL/LTR (`i18n.ts`), lazy-loaded pages, 180+ backend test files + Vitest + Playwright E2E/Visual baselines.

### Key Architectural & Commercial Gaps Identified
1. **Desktop Packaging & Native Hardware Bridge**: Currently runs via developer `start.bat` launching two raw terminals + browser tab. No single-click `.exe`, no silent 80mm thermal receipt printing, no system tray, no persistent `%APPDATA%` data isolation across upgrades, and no GUI switcher between Standalone Local Mode and LAN Multi-POS PostgreSQL Mode.
2. **Database High-Concurrency & Query Scaling Bottlenecks**:
   - `WRITE_LOCK` (`threading.RLock`) was applied unconditionally even on PostgreSQL, serializing writes unnecessarily and lacking cross-process `pg_advisory_xact_lock` helpers for multi-worker deployments (`WEB_CONCURRENCY > 1`).
   - SQLite lacked performance PRAGMAs (`synchronous=NORMAL`, 64MB `cache_size`, 256MB `mmap_size`, `temp_store=MEMORY`).
   - Duplicate per-request JWT decode + `SELECT * FROM users` in both `branch_scope` and `get_current_user`.
   - Unbounded/unoptimized hotspots: `_dashboard_data` and `_reorder_suggestions` hydrated all `Medicine` ORM rows in memory; `/api/expirations` had no pagination (`limit`/`offset`); `/api/sales` lacked `offset` + `X-Total-Count`; `purchase_order_items.purchase_order_id` and composite `(branch_id, status, expiry_date)` / `(branch_id, status, created_at)` indexes were missing.
3. **UI Color Tokens, Dark Mode & Monolithic Files**:
   - No semantic Tailwind v4 `@theme` Design Tokens or Dark Mode (critical for 12-hour night-shift pharmacists).
   - `POSPage.tsx` (1,323 lines), `core.py` (1,625 lines), and `operations.py` (1,496 lines) needed domain modularization.
   - Missing Arabic letter normalization (`ا/أ/إ/آ`, `ه/ة`, `ي/ى`) in POS client search, minor untranslated table headers in POS/Expirations, and no "No Open Shift" warning banner on POS.
4. **Commercial & Clinical Differentiation Gaps**:
   - No dedicated 1-click **Smart Drug Alternatives / Generics (`F3`)** drawer with cross-branch availability.
   - No real-time **Clinical Safety Guardrails** (duplicate active ingredient detection, high-risk Drug-Drug Interactions, patient allergy & chronic condition cross-checking).
   - No **GS1 DataMatrix 2D Barcode** parser `(01)/(17)/(10)/(21)`.
   - No **Shortage Radar (سجل النواقص)** or **Chronic Patient Refill Radar** with WhatsApp notification bridge.
   - No **ETA E-Receipt / ZATCA TLV QR** offline canonical payload engine.

---

## 2. Formal Functional Requirements (FR-01 .. FR-20)

| ID | Domain | Requirement Specification |
| :--- | :--- | :--- |
| **FR-01** | **Desktop Runtime** | Single-instance Electron 35+ Windows application with splash screen, system tray, automatic FastAPI supervisor in Local mode, and persistent `%APPDATA%/PharmaCore ERP` data/backup isolation. |
| **FR-02** | **LAN Multi-POS** | GUI mode switcher between **Local Standalone** (SQLite WAL or local PG16) and **LAN Pharmacy Server** (`http://<server-ip>:8000` backed by PostgreSQL 16) with live `/api/health` connection tester. |
| **FR-03** | **Thermal Printing** | Silent 80mm / 58mm receipt printing via Electron IPC (`webContents.print({ silent: true })`) with configurable Windows printer selection, fallback to browser print dialog, and multi-copy support. |
| **FR-04** | **POS & FEFO** | Barcode-first POS supporting Box / Strip / Tablet fractional selling, strict FEFO batch deduction, automatic expired-batch blocking, held carts (`F6`/`F7`), multi-payment (`cash`, `card`, `instapay`, `wallet` with fee, `credit` requiring registered customer), and idempotent checkout. |
| **FR-05** | **Smart Alternatives** | Instant `F3` / button lookup on any medicine (in search or cart) returning **Exact Generics** (same normalized `active_ingredient` + `strength`) and **Therapeutic Peers** sorted by branch stock availability & price, plus stock at sibling branches. |
| **FR-06** | **Clinical Safety** | Real-time cart & customer validation detecting: (a) duplicate active ingredients, (b) high-risk Drug-Drug Interactions (DDI), (c) customer allergy/chronic condition conflicts, and (d) prescription-only flags. |
| **FR-07** | **GS1 DataMatrix 2D** | Parse GS1 2D barcodes `(01) GTIN (17) YYMMDD Expiry (10) Batch (21) Serial` in both POS (instant expiry check) and PO Receiving / Batch entry. |
| **FR-08** | **Shift & Blind Drawer** | One open shift per branch (DB partial unique index), blind cash count on close & handover, mandatory variance reason, drawer expense/cash-out approval workflow, and owner-only reopen with audit trail. |
| **FR-09** | **Shared-Device PIN** | Fast cashier switching via 4-6 digit PBKDF2-hashed PIN (`X-Active-User-Id` mismatch protection `409`), idle auto-lock, and automatic `WorkSession` tracking. |
| **FR-10** | **Shortage Radar** | 1-click shortage logging from POS or Inventory (`open | ordered | fulfilled | cancelled`) with demand aggregation and 1-click WhatsApp customer notification when restocked. |
| **FR-11** | **Chronic Refill Radar** | Automated list of chronic patients whose `next_refill_date` is overdue or due within N days, showing last dispensed drugs and 1-click WhatsApp refill reminder. |
| **FR-12** | **ETA / ZATCA Ready** | Canonical ETA E-Receipt JSON builder, deterministic receipt UUID, and Base64 TLV QR code generator with offline queue status (`pending_config | queued | submitted`). |
| **FR-13** | **Inventory & Stocktake** | Multi-branch inventory overview, paginated expirations (`limit`/`offset`/`days` filter), atomic stock adjustments, batch-verified stocktake, and inter-branch stock transfers. |
| **FR-14** | **Purchasing & Suppliers** | Purchase orders, FEFO batch receiving with price-change tracking, supplier payments, payables aging, and supplier returns with credit notes. |
| **FR-15** | **HR, Rota & Payroll** | Attendance (manual + session mirror), shift rota with PG overlap exclusion constraint, leaves/hourly permissions, salary advances & monthly installments, payroll month lock, and bilingual PDF payslips / Excel exports. |
| **FR-16** | **Finance & Reports** | P&L including payroll, expense management, daily closing slip, branch comparison, employee sales, product movement, and owner KPI digest. |
| **FR-17** | **RBAC & Overrides** | 4 stored roles (`admin`, `pharmacist`, `assistant`, `delivery`) + per-employee allow/deny capability & page overrides + strict server-side `branch_scope`. |
| **FR-18** | **Backup & Restore** | Encrypted/atomic SQLite snapshots and PostgreSQL `pg_dump -Fc` / `pg_restore` with automatic pre-restore safety backup, dry-run verification, and scheduled auto-backups. |
| **FR-19** | **Bilingual & Theme** | Full Arabic (RTL, Cairo font, Eastern Arabic numerals) and English (LTR, Plus Jakarta Sans) + Refined Deep Clinical Teal Light/Dark mode (`@theme` tokens). |
| **FR-20** | **Audit & Diagnostics** | Immutable `audit_logs` with `session_id`, `branch_id`, `request_id`, severity, CSV/Excel export, and redacted owner diagnostics bundle. |

---

## 3. Non-Functional Requirements (NFR-01 .. NFR-12)

| ID | Category | Measurable SLA / Engineering Target |
| :--- | :--- | :--- |
| **NFR-01** | **Query Latency** | Medicine search (`pg_trgm` GIN / indexed) `< 25 ms` DB time at 50,000 SKUs; POS checkout end-to-end `< 150 ms` warm; Dashboard summary `< 100 ms` via SQL aggregates. |
| **NFR-02** | **Scale & Concurrency** | Support `50,000+` medicines, `500,000+` sales rows, and `10+` simultaneous LAN POS terminals on PostgreSQL 16 (`WEB_CONCURRENCY >= 2` using `SELECT FOR UPDATE` + `pg_advisory_xact_lock`). |
| **NFR-03** | **Financial Integrity** | Zero binary float storage for money (`Numeric(14,2)` / `Numeric(14,4)`), `Decimal` arithmetic with `ROUND_HALF_UP`, `Idempotency-Key` replay protection, and `If-Match` ETag optimistic locking on catalog/user/supplier/expense updates. |
| **NFR-04** | **Offline Resilience** | 100% of fonts, icons, barcode/QR renderers, clinical rules, and database storage run locally with zero external internet dependency. |
| **NFR-05** | **Data Durability** | SQLite WAL + `synchronous=NORMAL` + `busy_timeout=15000`; PostgreSQL `pool_pre_ping=True`; encrypted scheduled backups stored outside application install folder (`userData/backups`). |
| **NFR-06** | **Security** | PBKDF2-SHA256 (600k iter), 12h HS256 JWT with `jti` revocation denylist & `token_version`, 0600 `.secret_key`, DB-backed exponential login throttle, `allow_inf_nan=False` + `MAX_MONEY` bounds, `PHARMACORE_STRICT_CONFIG=1` in production. |
| **NFR-07** | **Timezone Correctness** | All timestamps & invoice year rollovers evaluated in pharmacy local timezone (`PHARMACORE_TZ=Africa/Cairo`) via `app/clock.py` and `localDate.ts`. |
| **NFR-08** | **Accessibility (a11y)** | WCAG 2.1 AA contrast (`>= 4.5:1`) in both Light and Dark clinical themes, keyboard-first POS navigation (`F2`, `F3`, `F4`, `F6`, `F7`, `Enter`, `Escape`), skip-to-content link, and dialog focus trapping. |
| **NFR-09** | **Bundle Performance** | Route-level `React.lazy` code splitting with initial entry JS `< 150 KB` gzip and automated verification via `scripts/check-bundle-budget.mjs`. |
| **NFR-10** | **Maintainability** | Modular domain routers (`< 500` lines/module target), extracted POS sub-components, single-head Alembic migrations (`0001`..`0014`), ruff + TypeScript strict build + Vitest + Pytest gates. |

---

## 4. Competitor Benchmark Matrix (مقارنة السوق والميزة التنافسية)

| Capability | PharmaSync / Eco Nozom (EG) | DawaTech / Belal (SA) | PioneerRx / Liberty (US) | **PharmaCore v2.0 Desktop** |
| :--- | :---: | :---: | :---: | :---: |
| **Offline-First Desktop + LAN PG16** | Partial (local DB) | Cloud-dependent | Heavy Windows SQL | **Yes (Electron + SQLite WAL / PG16 Hybrid)** |
| **FEFO + Box/Strip/Tablet Fractions** | Yes | Yes | Partial (US packs) | **Yes (Strict atomic batch + loose units)** |
| **Blind Cash Drawer + Shift Handover** | Basic | Basic | Basic | **Best-in-Class (Blind count, handover, cash-out approval)** |
| **Shared-Device PIN & Session Attribution** | No | No | Basic | **Best-in-Class (PIN switch, `409` stale tab guard, `session_id`)** |
| **Built-in HR, Rota, Advances, Payroll PDF** | No (add-on) | Basic | No | **Yes (Full attendance, rota overlap guard, advances, PDF payslips)** |
| **Instant Generics (`F3`) + Cross-Branch** | Yes | Yes | Yes | **Yes (Normalized ingredient + strength + sibling branch stock)** |
| **Real-Time Clinical DDI & Allergy Alerts** | Rare / Paid | Limited | Yes (Paid DB) | **Yes (Built-in offline DDI + duplicate ingredient + patient allergy)** |
| **GS1 2D DataMatrix Parser** | Partial | Yes (RSD) | Yes | **Yes (`(01)(17)(10)(21)` + instant expiry guard)** |
| **Shortage & Chronic Refill WhatsApp Radar** | Basic | Basic | Paid SMS | **Yes (1-click WhatsApp bridge, zero SMS cost)** |
| **Bilingual AR (RTL) / EN (LTR) + Dark Mode** | AR-only legacy UI | Mixed | EN-only | **Yes (Modern Tailwind 4 Clinical Teal + Dark Mode)** |

---

## 5. Software Factory Architecture & 3-Week Commercial Launch Plan

```
+-------------------------------------------------------------------+
|                   Electron 35+ Desktop Shell                      |
|  [Splash / Tray]  [Silent 80mm Print IPC]  [Config: Local vs LAN] |
|  [Loopback Static UI Server + /api/* Reverse Proxy]               |
+---------------------------------+---------------------------------+
                                  |
             +--------------------+--------------------+
             | Local Mode                              | LAN Multi-POS Mode
             v                                         v
+-------------------------+               +-------------------------+
| Local FastAPI Child     |               | Dedicated Pharmacy PC   |
| 127.0.0.1:18420         |               | FastAPI (N workers)     |
| SQLite WAL (64MB Cache) |               | PostgreSQL 16           |
| or Local PostgreSQL 16  |               | SELECT FOR UPDATE +     |
+-------------------------+               | pg_advisory_xact_lock   |
                                          +-------------------------+
```

### 3-Week Production Rollout Roadmap
- **Week 1 (Engineering & Packaging — Executed Now):** Software Factory modularization, PG16 concurrency hardening, Clinical Teal Dark Mode, Clinical Guardrails / Alternatives / GS1 / Shortage & Refill Radar / ETA E-Receipt offline queue, Electron 35 Windows `.exe` packaging.
- **Week 2 (Seed Catalog & Pilot Hardware Testing):** Import official Egyptian drug catalog (~15,000–25,000 SKUs via validated CSV), test real 80mm USB thermal printer (Xprinter/Epson) + USB 1D/2D barcode scanner + RJ11 cash drawer kick on pilot pharmacy PC.
- **Week 3 (Pilot Launch & Commercial Licensing):** Run `backend/scripts/go_live_check.py --run-drill` on target pharmacy PG16 server, onboard 2 pilot pharmacies in Cairo with daily encrypted off-site backups, and connect live ETA E-Receipt signing certificate when customer tax credentials are issued.
