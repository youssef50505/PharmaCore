# PharmaCore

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
