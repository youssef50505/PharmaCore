# PharmaCore

[![CI](https://github.com/youssef50505/PharmaCore/actions/workflows/ci.yml/badge.svg)](https://github.com/youssef50505/PharmaCore/actions/workflows/ci.yml) [![CodeQL](https://github.com/youssef50505/PharmaCore/actions/workflows/codeql.yml/badge.svg)](https://github.com/youssef50505/PharmaCore/actions/workflows/codeql.yml) [![Release](https://img.shields.io/github/v/release/youssef50505/PharmaCore)](https://github.com/youssef50505/PharmaCore/releases/latest)

نظام إدارة صيدلية كامل، بالعربي (RTL) والإنجليزي، بالجنيه المصري.
A full pharmacy management system, bilingual (Arabic RTL / English LTR), priced in EGP.

**Stack:** FastAPI + SQLAlchemy (SQLite WAL by default, PostgreSQL 16 via `DATABASE_URL`), React 19 + TypeScript + Vite 8 + Tailwind CSS 4, and Electron Desktop with a bundled PyInstaller FastAPI sidecar.

| Dashboard | POS |
| :--- | :--- |
| ![Dashboard](docs/screenshots/dashboard.png) | ![POS](docs/screenshots/pos.png) |
| **Finance** | **Shift and cash drawer** |
| ![Finance](docs/screenshots/finance.png) | ![Shifts](docs/screenshots/shifts.png) |

## تشغيل سريع (عربي)

المطلوب: Python 3.11+ (يفضّل 3.13) و Node.js 20.19+ أو 22.12+ (ده اللي Vite 8 بيطلبه؛ الـ CI بيستخدم Node 22).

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

على Windows ممكن دبل كليك على [`start.bat`](start.bat) للويب أو [`start-desktop.bat`](start-desktop.bat) لتطبيق سطح المكتب.
أول تشغيل بيعمل بيانات تجريبية وحسابات تجربة (الجدول تحت). للتشغيل الحقيقي شوف "Configuration".

Detailed guides live in [`docs/`](docs/) and the high-level diagram is in [`ARCHITECTURE.md`](ARCHITECTURE.md).

## Quick start (English)

Requirements: Python 3.11+ (3.13 recommended), Node.js 20.19+ or 22.12+ (required by Vite 8; CI uses Node 22).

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

## Download (Windows installer)

Every release publishes a ready Windows installer on the **[Releases page](https://github.com/youssef50505/PharmaCore/releases)**: download the latest `PharmaCore-ERP-Setup-*.exe` and run it. Installed apps update themselves automatically when a new release is published.

تحميل نسخة الويندوز: افتح صفحة **[Releases](https://github.com/youssef50505/PharmaCore/releases)** وحمّل أحدث ملف `PharmaCore-ERP-Setup-*.exe` وشغّله. البرنامج بيحدّث نفسه تلقائياً مع كل نسخة جديدة.

> **ملاحظة SmartScreen:** المثبّت غير موقّع رقمياً حالياً (التوقيع المجاني عبر SignPath قيد التجهيز)، فويندوز ممكن يعرض "Windows protected your PC" عند أول تشغيل. دوس **More info** ثم **Run anyway** بعد ما تتأكد إن الملف من صفحة الإصدارات الرسمية وتقارن بصمة SHA-256 في ملاحظات الإصدار.
>
> **SmartScreen note:** the installer is currently unsigned (free SignPath signing is being set up), so Windows may warn on first run. Choose **More info** then **Run anyway** after confirming the file came from the official Releases page and matches the SHA-256 in the release notes.

Older installers stay on the Releases page. To go back to a previous version see [docs/reinstall-old-version.md](docs/reinstall-old-version.md) (عربي + English).

Free code signing provided by SignPath.io, certificate by SignPath Foundation

## Demo accounts

Only exist while `PHARMACORE_DEMO_DATA=1`.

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
| `PHARMACORE_DEMO_DATA` | `1` creates the sample data and demo accounts (local trial only). Default: off, which starts empty and the first-run wizard creates the owner. |
| `PHARMACORE_ADMIN_PASSWORD` | Owner password when demo data is off (headless setup: one `admin` account, no wizard). If empty, the database stays empty and the first-run setup wizard in the UI creates the pharmacy and the owner account instead (`GET /api/setup/state`, `POST /api/setup/bootstrap`). Nothing is printed to the log except a line telling you to open the app. |
| `PHARMACORE_SECRET_KEY` | JWT signing key, a long random string. If empty, a random key is created once in `backend/data/.secret_key`. |
| `DATABASE_URL` | PostgreSQL URL for hosted use. SQLite on a serverless host is erased on restart. |
| `PHARMACORE_CORS_ORIGINS` | Comma separated list of allowed browser origins. Default: the local Vite ports. |

Production checklist: [docs/security-production.md](docs/security-production.md).

## Architecture in one minute

```
desktop/ (Electron + PyInstaller sidecar)  --IPC / Loopback-->  frontend/ (React SPA)  --REST /api/* + JWT-->  backend/app (FastAPI)  -->  SQLAlchemy  -->  SQLite WAL / PostgreSQL 16
```

- `backend/app/main.py` creates the app, CORS, security headers, and startup schema guards, mounting all routers from `backend/app/api/router_registry.py`.
- `backend/app/` is structured as a **Domain-Driven Modular Monolith** across `core/`, `shared/`, `models/`, `schemas/`, `api/`, and bounded `modules/<domain>/` (`auth`, `catalog`, `inventory`, `pos`, `purchasing`, `customers`, `finance`, `hr`, `analytics`, `eptts`, `platform`). Full mapping: [backend/app/ARCHITECTURE_MAP.md](backend/app/ARCHITECTURE_MAP.md); routes: [docs/architecture/api-overview.md](docs/architecture/api-overview.md).
- `app/core/permissions.py` is the single place where role rules live. `app/core/security.py` has JWT, password hashing and the audit log helper.
- `frontend/src/` follows a **Feature-Sliced** layout (`app/`, `shared/`, `modules/<domain>/`) using `@/*` path aliases; `@/shared/i18n/i18n` holds Arabic/English helpers and `@/shared/api/api` wraps every request. Full mapping: [frontend/src/ARCHITECTURE_MAP.md](frontend/src/ARCHITECTURE_MAP.md).
- `desktop/src/` is a modular Electron main/preload shell (`window/`, `security/`, `server/`, `setup/`, `hardware/`, `ipc/`, `lifecycle/`, `backup/`, `sidecar/`, `updater/`). Full mapping: [desktop/src/ARCHITECTURE_MAP.md](desktop/src/ARCHITECTURE_MAP.md).
- Money columns are exact `NUMERIC` (`Money` = 14,2 and `Price` = 14,4 in `backend/app/models/base.py`), so SQL sums and comparisons do not drift. Money maths goes through the `Decimal` helpers in `backend/app/shared/services.py`; values read back through SQLAlchemy arrive as floats so the routers and the JSON API stay unchanged.

More detail: [ARCHITECTURE.md](ARCHITECTURE.md), [Architecture overview](docs/architecture/overview.md) (layers, module checklists, DB strategy, desktop sidecar), the [documentation index](docs/README.md), and the [original notes](docs/architecture/architecture.md).

## Features

Dashboard, medicines with batches and CSV/Excel catalog import/export, POS with FEFO batch allocation and bilingual receipts, inventory and stocktake, expiry management, suppliers and purchase orders, customers and loyalty, finance (P&L, expenses, ETA e-receipt outbox), EPTTS GS1 track-and-trace, employees with attendance and shifts (blind cash count, drawer payments, closing slip), reports with PDF and Excel export, notifications, barcode and QR studio, multi-branch transfers, security (audit log with hash chain, encrypted backup and restore), settings, light and dark themes.

## Roles

Owner (`admin`), shift manager, pharmacist, assistant, cashier, inventory manager, delivery. The database stores four roles (`admin`, `pharmacist`, `assistant`, `delivery`); `cashier`, `shift_manager` and `inventory_manager` are aliases that behave like one of those four (`app/core/permissions.py`). Finance and profit are owner-only. The full matrix is in [docs/security/roles-and-permissions.md](docs/security/roles-and-permissions.md).

## Tests

Backend: the whole suite runs in **one pytest process** (this is what CI does). `backend/tests/conftest.py` uses a throwaway database and resets shared state between modules:

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -q   # or: ./scripts/verify.sh
```

Frontend:

```bash
cd frontend
npm run build        # type check + production build
npm run test         # vitest
npm run test:e2e     # playwright (starts the API and the UI itself, see frontend/playwright.config.ts)
```

Desktop & one-command Windows verification (runs backend `ruff` + parallel `pytest`, frontend `tsc`/`vitest`/`build`/450 KB bundle budget, and desktop `build`/`test`):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify.ps1
```

## Contributing

Short version: branch from `main`, open a small pull request, keep CI green, never push to `main`. Details in [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

Start at the [documentation index](docs/README.md).

- [Architecture diagram](ARCHITECTURE.md), [Architecture notes](docs/architecture/architecture.md), [API overview](docs/architecture/api-overview.md)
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
