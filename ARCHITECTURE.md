# PharmaCore — Architecture Diagram

```
┌──────────────────────────────────────────────────────────────┐
│  DESKTOP (Electron + PyInstaller FastAPI Sidecar)            │
│  src/window/ · src/security/ · src/server/ · src/setup/      │
│  src/hardware/ · src/ipc/ · src/lifecycle/ · src/backup/     │
│  src/sidecar/ · src/updater/ · src/config/ · src/logging/    │
└───────────────────────────┬──────────────────────────────────┘
                            │ IPC + Loopback HTTP Proxy
┌───────────────────────────┴──────────────────────────────────┐
│  FRONTEND (React 19 + TypeScript + Vite 8 SPA)               │
│  src/app/ · src/modules/ (14 domains) · src/shared/ · test/  │
└───────────────────────────┬──────────────────────────────────┘
                            │ REST /api/* + JWT Bearer
┌───────────────────────────┴──────────────────────────────────┐
│  BACKEND (FastAPI Domain-Driven Modular Monolith)            │
│  app/main.py · app/api/ · app/core/ · app/shared/            │
│  app/models/ · app/schemas/ · app/modules/ (12 domains)      │
└───────────────────────────┬──────────────────────────────────┘
                            │ SQLAlchemy 2 + Alembic
┌───────────────────────────┴──────────────────────────────────┐
│  DATABASE (SQLite WAL local / PostgreSQL 16 LAN & Server)    │
│  Migrations: backend/migrations/versions/                    │
└──────────────────────────────────────────────────────────────┘
```

## Directory Structure

### Backend (`backend/`)
```
backend/
  app/
    core/              Cross-cutting infrastructure (database, security, errors, i18n, clock, permissions)
    modules/<domain>/  DDD bounded contexts (analytics, auth, catalog, contacts, customers, eptts, finance, hr, inventory, platform, pos, purchasing)
    models/            Domain-split SQLAlchemy ORM models
    schemas/           Domain-split Pydantic v2 schemas
    shared/            Shared utilities (pagination, search, dedupe, services, fonts)
    api/               Router registry (router_registry.py) + thin legacy aggregators
    main.py            FastAPI application factory & lifespan
  migrations/          Alembic database migrations (0001..0100)
  tests/               pytest test suite (the whole suite runs in one process, like CI)
  scripts/             CLI utilities, sample datasets, maintenance & benchmark scripts
```

Full map: [`backend/app/ARCHITECTURE_MAP.md`](backend/app/ARCHITECTURE_MAP.md)

### Frontend (`frontend/`)
```
frontend/src/
  app/                 Composition root (App, Layout, ErrorBoundary, cross-module guards)
  modules/<name>/      14 feature-sliced domains (each exposes index.ts barrel)
  shared/              Shared UI, hooks, API client, i18n, state, types (never imports modules/app)
  test/                Vitest setup + test helpers
```

Full map: [`frontend/src/ARCHITECTURE_MAP.md`](frontend/src/ARCHITECTURE_MAP.md)

### Desktop (`desktop/`)
```
desktop/src/
  window/              Window management, tray, menus, notifier, status labels
  security/            CSP (hash-pinned local pages), navigation guards, install hardening
  server/              LAN discovery, loopback reverse proxy, server health monitor
  setup/               First-run wizard, provisioning, engine API client
  hardware/            Silent thermal printer, ESC/POS drawer kick, GS1 barcode scanner, calibration
  ipc/                 Centralized IPC channels, sender guards, input validators, handlers
  lifecycle/           App lifecycle, LAN monitoring, graceful shutdown
  logging/             Rotating file logger
  backup/              Local SQLite backup, USB export, scheduler
  config/              Atomic client configuration store
  shared/              IPC channel constants, shared types, CLI args
  sidecar/             PyInstaller FastAPI sidecar manager, health watchdog, failure recovery
  updater/             GitHub Releases auto-updater
```

Full map: [`desktop/src/ARCHITECTURE_MAP.md`](desktop/src/ARCHITECTURE_MAP.md)

## Technology Stack

| Layer      | Technology |
|------------|------------|
| Backend    | Python 3.12+ (3.13 shipped), FastAPI, SQLAlchemy 2, Pydantic v2, Alembic |
| Frontend   | React 19, TypeScript, Vite 8, Tailwind CSS 4 |
| Desktop    | Electron 45 + PyInstaller FastAPI sidecar (NSIS Windows installer) |
| Database   | SQLite WAL (single-PC local) / PostgreSQL 16 (LAN multi-POS & Docker server) |
| Testing    | pytest (~930 files), Vitest (frontend + desktop), Playwright E2E + visual baselines |
| Quality    | Ruff, TypeScript strict check, gzip frontend bundle budget: 110 KB entry, 130 KB heaviest chunk, 160 KB first load, 415 KB total (the setup screens sit in their own 25 KB chunk outside the total) |
| CI / CD    | GitHub Actions (`ci.yml`, `desktop-release.yml`) |

## Quick Start

```bash
# Backend API (http://127.0.0.1:8000)
cd backend && pip install -r requirements.txt && python -m uvicorn app.main:app --reload

# Frontend SPA (http://localhost:5173)
cd frontend && npm ci && npm run dev

# Desktop Shell (requires backend/.venv and frontend/dist)
cd desktop && npm ci && npm start
```

Or on Windows: double-click `start.bat` (web) or `start-desktop.bat` (desktop).

## Documentation

See [`docs/README.md`](docs/README.md) for the master documentation index (`docs/architecture/`, `docs/operations/`, `docs/security/`, `docs/compliance/`, `docs/reviews/`).
