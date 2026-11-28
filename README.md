# PharmaCore

<<<<<<< HEAD
Pharmaceutical POS system: backend (FastAPI modular monolith), web frontend (Vite), desktop app (Electron).

---

## Architecture Overview

```
┌──────────────────────────────────────────────────────────────┐
│  DESKTOP (Electron)                                          │
│  src/window/ · src/security/ · src/server/ · src/setup/    │
│  src/hardware/ · src/ipc/ · src/lifecycle/ · src/logging/  │
└───────────────────────────┬──────────────────────────────────┘
                            │ IPC
┌───────────────────────────┴──────────────────────────────────┐
│  FRONTEND (Vite SPA)                                         │
│  src/app/  src/modules/  src/shared/  src/test/              │
└───────────────────────────┬──────────────────────────────────┘
                            │ HTTP
┌───────────────────────────┴──────────────────────────────────┐
│  BACKEND (FastAPI)                                           │
│  app/main.py · app/core/ · app/shared/ · app/modules/        │
│  app/models/ · app/schemas/                                  │
└───────────────────────────┬──────────────────────────────────┘
                            │ PostgreSQL 16
┌───────────────────────────┴──────────────────────────────────┐
│  DATABASE (PostgreSQL)                                       │
│  Migrations: alembic/versions/                               │
└──────────────────────────────────────────────────────────────┘
```

## Directory Structure

### Backend (`backend/`)
```
backend/
  app/
    core/            Cross-cutting infrastructure (database, security, errors, i18n)
    modules/<domain>/  DDD bounded contexts (auth, catalog, inventory, pos, hr, finance, etc.)
    models/          SQLAlchemy ORM models
    schemas/         Pydantic v2 schemas
    shared/          Shared utilities (pagination, search, dedupe)
    api/             Router registry (router_registry.py)
    main.py          FastAPI application factory
  migrations/        Alembic database migrations
  tests/             pytest test suite
  scripts/           CLI utilities and maintenance scripts
```

### Frontend (`frontend/`)
```
frontend/src/
  app/             Composition root (App, Layout, ErrorBoundary)
  modules/<name>/  Feature modules (auth, catalog, inventory, pos, hr, etc.)
  shared/          Shared UI, hooks, API, i18n, state
  test/            Test setup + helpers
```

### Desktop (`desktop/`)
```
desktop/src/
  window/          Window management, tray, menus, notifier
  security/        CSP, install, navigation guards
  server/          LAN discovery, loopback, server monitoring
  setup/           First-run wizard, provisioning
  hardware/        Printer, scanner, calibration
  ipc/             Inter-process communication
  lifecycle/       App lifecycle, LAN monitoring, shutdown
  logging/         Logging
  backup/          Local backup, scheduler
  config/          Client store
  shared/          Channels, types
  sidecar/         Failure, health, manager
  updater/         Auto-updater
```

## Technology Stack

| Layer       | Technology               |
|-------------|--------------------------|
| Backend     | Python 3.12, FastAPI, SQLAlchemy, PostgreSQL 16 |
| Frontend    | React, Vite, TypeScript, Tailwind CSS |
| Desktop     | Electron + Tauri (sidecar) |
| Database    | PostgreSQL 16 |
| Migrations  | Alembic |
| Tests       | pytest, vitest |
| CI          | GitHub Actions |
```

## Quick Start

```bash
cd backend   # .venv/bin/activate && pip install -r requirements.txt
cd frontend  # npm install && npm run dev
cd desktop   # npm install && npm run electron
```

## Documentation

See `docs/architecture/` for system design, `docs/reviews/` for audit findings, `docs/operations/` for ops.
=======
نظام إدارة صيدلية كامل، بالعربي (RTL) والإنجليزي، بالجنيه المصري.
A full pharmacy management system, bilingual (Arabic RTL / English LTR), priced in EGP.

**Stack:** FastAPI + SQLAlchemy (SQLite by default, PostgreSQL via `DATABASE_URL`) and React 19 + TypeScript + Vite + Tailwind 4.

| Dashboard | POS |
| :--- | :--- |
| ![Dashboard](docs/screenshots/dashboard.png) | ![POS](docs/screenshots/pos.png) |
| **Finance** | **Shift and cash drawer** |
| ![Finance](docs/screenshots/finance.png) | ![Shifts](docs/screenshots/shifts.png) |

## تشغيل سريع (عربي)

المطلوب: Python 3.11+ و Node.js 20.19+ أو 22.12+ (ده اللي Vite 8 بيطلبه؛ الـ CI بيستخدم Node 22).

```bash
git clone https://github.com/youssef50505/PharmaCore.git
cd PharmaCore

# الترمينال الأول: الـ API على http://127.0.0.1:8000
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# الترمينال التاني: الواجهة على http://localhost:5173
cd frontend
npm ci
npm run dev
```

على Windows ممكن دبل كليك على `start.bat`.
أول تشغيل بيعمل بيانات تجريبية وحسابات تجربة (الجدول تحت). للتشغيل الحقيقي شوف "الإعدادات".

Detailed guides live in [`docs/`](docs/): the list is at the end of this file.

## Quick start (English)

Requirements: Python 3.11+, Node.js 20.19+ or 22.12+ (what Vite 8 requires; CI uses Node 22).

```bash
git clone https://github.com/youssef50505/PharmaCore.git
cd PharmaCore

# Terminal 1: API on http://127.0.0.1:8000 (interactive docs at /docs)
cd backend && pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: UI on http://localhost:5173
cd frontend && npm ci && npm run dev
```

The first start seeds demo data and demo accounts. For a real pharmacy see Configuration.

## Desktop App (Windows)

PharmaCore ships as a standalone Windows desktop application (Electron + bundled PyInstaller FastAPI engine) supporting both **Local Mode** (single-PC SQLite WAL in `%APPDATA%\PharmaCore ERP\data`) and **LAN Multi-POS Mode** (multiple counters connected to one PostgreSQL 16 pharmacy server), with silent 80mm/58mm thermal printing, ESC/POS cash drawer kick, GS1 2D barcode scanning, and USB backup export.

- **Commercial Installer (Zero Python / Zero Node.js)**: Download `PharmaCore-ERP-Setup-*.exe` from the project's GitHub **Releases** page (built, install-tested and published automatically on `v*` tags via [`.github/workflows/desktop-release.yml`](.github/workflows/desktop-release.yml)) and run the wizard — nothing else needs to be installed on the pharmacy PC.
- **Run from Source on Windows**: After setting up `backend\.venv`, double-click [`start-desktop.bat`](start-desktop.bat) (verifies `.venv`, builds `frontend\dist` if needed, installs `desktop\node_modules` if needed, and starts Electron).

Full packaging, LAN setup, hardware calibration, and safety guide: **[Desktop & Hardware Operations Guide](docs/operations/desktop-guide.md)**.

## Demo accounts

Only exist while `PHARMACORE_DEMO_DATA` is not `0`.

| Role | Username | Password |
| :--- | :--- | :--- |
| Owner (admin) | `admin` | `admin123` |
| Shift manager | `shift` | `shift123` |
| Pharmacist | `pharmacist` | `pharma123` |
| Assistant | `assistant` | `assist123` |
| Assistant (cashier login) | `cashier` | `cash123` |
| Inventory manager | `inventory` | `inv123` |
| Delivery | `delivery` | `deliver123` |

## Configuration

`.env.example` lists the common ones and [docs/env-vars.md](docs/env-vars.md) has every variable with its default and where it is used. The backend does not read a `.env` file by itself, so export the values in the shell (or your host's settings) that starts it. All of them are optional for local development.

| Variable | What it does |
| :--- | :--- |
| `PHARMACORE_DEMO_DATA` | `0` creates one branch and one `admin` account with no sample data. Default: demo data on. |
| `PHARMACORE_ADMIN_PASSWORD` | Owner password when demo data is off (headless setup: one `admin` account, no wizard). If empty, the database stays empty and the first-run setup wizard in the UI creates the pharmacy and the owner account instead (`GET /api/setup/state`, `POST /api/setup/bootstrap`). Nothing is printed to the log except a line telling you to open the app. |
| `PHARMACORE_SECRET_KEY` | JWT signing key, a long random string. If empty, a random key is created once in `backend/data/.secret_key`. |
| `DATABASE_URL` | PostgreSQL URL for hosted use. SQLite on a serverless host is erased on restart. |
| `PHARMACORE_CORS_ORIGINS` | Comma separated list of allowed browser origins. Default: the local Vite ports. |

Production checklist: [docs/security-production.md](docs/security-production.md).

## Architecture in one minute

```
frontend/ (React SPA)  --REST /api/* + JWT-->  backend/app (FastAPI)  -->  SQLAlchemy  -->  SQLite / PostgreSQL
```

- `backend/app/main.py` creates the app, CORS, security headers, and startup schema upgrades, mounting all routers from `backend/app/api/router_registry.py`.
- `backend/app/` is structured as a **Domain-Driven Modular Monolith** across `core/`, `shared/`, `models/`, `schemas/`, `api/`, and bounded `modules/<domain>/` (`auth`, `catalog`, `inventory`, `pos`, `purchasing`, `customers`, `finance`, `hr`, `analytics`, `platform`). Full mapping: [backend/app/ARCHITECTURE_MAP.md](backend/app/ARCHITECTURE_MAP.md); routes: [docs/architecture/api-overview.md](docs/architecture/api-overview.md).
- `app/core/permissions.py` is the single place where role rules live. `app/core/security.py` has JWT, password hashing and the audit log helper.
- `frontend/src/` follows a **Feature-Sliced** layout (`app/`, `shared/`, `modules/<domain>/`) using `@/*` path aliases; `@/shared/i18n/i18n` holds Arabic/English helpers and `@/shared/api/api` wraps every request. Full mapping: [frontend/src/ARCHITECTURE_MAP.md](frontend/src/ARCHITECTURE_MAP.md).
- Money columns are exact `NUMERIC` (`Money` = 14,2 and `Price` = 14,4 in `backend/app/models/base.py`), so SQL sums and comparisons do not drift. Money maths goes through the `Decimal` helpers in `backend/app/shared/services.py`; values read back through SQLAlchemy arrive as floats so the routers and the JSON API stay unchanged.

More detail: [Architecture overview](docs/architecture/overview.md) (layers, module checklists, DB strategy, desktop sidecar), the [documentation index](docs/README.md), and the [original notes](docs/architecture/architecture.md).

## Features

Dashboard, medicines with batches and CSV import/export, POS with FEFO batch allocation and bilingual receipts, inventory and stocktake, expiry management, suppliers and purchase orders, customers and loyalty, finance (P&L, expenses), employees with attendance and shifts (blind cash count, drawer payments, closing slip), reports with PDF and Excel export, notifications, barcode and QR studio, multi-branch transfers, security (audit log, backup and restore), settings, light and dark themes.

## Roles

Owner (`admin`), shift manager, pharmacist, assistant, cashier, inventory manager, delivery. The database stores four roles (`admin`, `pharmacist`, `assistant`, `delivery`); `cashier`, `shift_manager` and `inventory_manager` are aliases that behave like one of those four (`app/core/permissions.py`). Finance and profit are owner-only. The full matrix is in [docs/roles-and-permissions.md](docs/security/roles-and-permissions.md).

## Tests

Backend: each test file creates its own temporary database, so run them **one file per process** (this is what CI does):

```bash
cd backend
pip install -r requirements-dev.txt
for f in tests/test_*.py; do python -m pytest "$f" -q || exit 1; done   # or: ./scripts/verify.sh
```

Frontend:

```bash
cd frontend
npm run build        # type check + production build
npm run test         # vitest
npm run test:e2e     # playwright (starts the API and the UI itself, see frontend/playwright.config.ts)
```

Desktop & one-command Windows verification (runs backend `ruff` + parallel `pytest`, frontend `tsc`/`vitest`/`build`/400 KB bundle budget, and desktop `build`/`test`):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify.ps1
```

## Contributing

Short version: branch from `main`, open a small pull request, keep CI green, never push to `main`. Details in [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

Start at the [documentation index](docs/README.md).

- [Architecture](docs/architecture/architecture.md), [API overview](docs/architecture/api-overview.md)
- [Roles and permissions](docs/security/roles-and-permissions.md), [Shifts and drawer](docs/architecture/shifts-and-drawer.md)
- [Shared device mode](docs/architecture/shared-device-mode.md), [Session attribution](docs/architecture/session-attribution.md)
- [Production readiness checklist](docs/operations/production-readiness.md), [Commercial desktop & hardware operations guide](docs/operations/desktop-guide.md), [Docker deployment (PostgreSQL + HTTPS)](docs/deployment-docker.md), [Migrations (Alembic)](docs/migrations.md)
- [Security and production](docs/security-production.md), [Vercel deployment](docs/deployment-vercel.md)
- [Local setup and git flow](docs/setup-local.md), [Changelog](docs/operations/changelog.md)
- [Environment variables (every variable and its default)](docs/env-vars.md), [Running the gates locally](docs/TESTING.md)
- [Database ERD](docs/database-erd.md), [Database load and search](docs/architecture/database-load-and-search.md)
- [Architecture gaps review (Arabic)](docs/architecture-gaps.md), [Go-live readiness](docs/operations/go-live-readiness.md)
- [Repo review and findings](docs/repo-review.md)
- [Repo completeness audit (fresh-clone check)](docs/reviews/repo-completeness-audit.md)
>>>>>>> origin/main
