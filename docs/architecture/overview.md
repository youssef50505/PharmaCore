# Architecture overview

PharmaCore is a **Domain-Driven Modular Monolith**: one FastAPI backend, one React SPA, one database,
shipped either as a Docker/PostgreSQL deployment or as an Electron desktop app with a bundled backend.

> Architecture maps: [Backend Architecture Map](../../backend/app/ARCHITECTURE_MAP.md) and
> [Frontend Architecture Map](../../frontend/src/ARCHITECTURE_MAP.md). Historical notes:
> [architecture.md](architecture.md) (original flat layout), [architecture-gaps](../architecture-gaps.md),
> and the product [software factory blueprint](../product/software-factory-blueprint.md).

## System context

```mermaid
flowchart LR
    subgraph Client
        SPA["React SPA (Vite)"]
        EL["Electron shell (desktop)"]
    end
    subgraph Server
        API["FastAPI app (app/main.py)"]
        DB[("PostgreSQL 16 / SQLite WAL")]
    end
    EL -- hosts --> SPA
    EL -- spawns sidecar --> API
    SPA -- "HTTPS /api" --> API
    API --> DB
```

## Backend

```
backend/app/
  main.py        # app factory: middleware, exception handlers, router registration, startup checks
  api/           # HTTP wiring shared by all domains: router aggregation, dependencies, versioning
  core/          # config, security, database/session, logging, errors, clock, request context
  shared/        # domain-agnostic helpers (money, dates, search, export, idempotency, pagination)
  models/        # SQLAlchemy models
  schemas/       # Pydantic schemas
  modules/<domain>/
    api/         # FastAPI routers for the domain (thin: parse, authorize, call domain logic, shape response)
    *.py         # domain logic & services (no FastAPI dependencies)
```

### Layering rules

```mermaid
flowchart TD
    main["main.py"] --> api["api/"]
    api --> modules["modules/&lt;domain&gt;/api"]
    modules --> logic["modules/&lt;domain&gt;/*_service.py"]
    logic --> models["models/ + schemas/"]
    logic --> shared["shared/"]
    logic --> core["core/"]
    shared --> core
    models --> core
```

- `core/` and `shared/` **never import from `modules/`**. `core/` imports nothing else in the app.
- `shared/` may import `core/` only; no `modules/`, no `api/`.
- `modules/<a>` must not reach into another module's internals (its `*_service.py` helpers). Call a public function exported by
  `<b>` or move the common code to `shared/`.
- Routers stay thin; business rules and money math live in the domain's `*_service.py` modules next to `api/` (see [accounting rules](../accounting-rules.md)).
- Only `main.py` and `api/` know the full list of modules.

### Checklist: add a backend domain module

1. Create `app/modules/<domain>/{__init__.py,api/}` and the domain's `*_service.py` modules.
2. Add models in `app/models/` and an Alembic migration (see [migrations](../migrations.md)); add schemas in `app/schemas/`.
3. Put rules in `*_service.py` with no FastAPI imports; keep functions pure where possible.
4. Write routers in `api/`, using the shared auth/permission dependencies; enforce branch scoping
   ([branch-scoping](branch-scoping.md)) and role checks ([roles](../security/roles-and-permissions.md)).
5. Register the router in `app/api/` (the aggregator), not in `main.py` directly.
6. Add tests under `backend/tests/` (logic unit tests plus an API test with permissions).
7. Update [api-overview](api-overview.md) and, for schema changes, the [ERD](../database-erd.md).
8. Run the gates in [TESTING](../TESTING.md).

## Frontend

```
frontend/src/
  app/                 # bootstrap, router, layout shell, cross-module integration guards
  shared/
    api/               # HTTP client, ETag/resilience, typed endpoints
    i18n/              # translations (ar/en), direction & date helpers
    lib/               # pure utilities (CSV, formatting, GS1, desktop IPC)
    hooks/             # reusable hooks
    state/             # AppContext (auth, lang, toast, branch state)
    ui/                # design-system primitives (DialogBox, Skeleton, MedImage, LoadError)
    types/             # shared TypeScript domain types
  modules/<m>/
    pages/             # route-level components
    components/        # module-private components
    lib/               # module-private logic and API calls
```

The `@/` alias maps to `frontend/src/` (Vite `resolve.alias` and `tsconfig` `paths`); use `@/shared/...` and
`@/modules/...` instead of long relative paths.

### Layering rules

```mermaid
flowchart TD
    app["app/"] --> modules["modules/&lt;m&gt;"]
    app --> shared["shared/"]
    modules --> shared
    modules -. "only via public index / route" .-> other["modules/&lt;other&gt;"]
```

- `shared/` **never imports `modules/` or `app/`**.
- `modules/<m>` imports `shared/` and itself; cross-module use goes through a small exported API or a route, never deep imports.
- Only `app/` wires modules into the router.

### Checklist: add a frontend module

1. Create `src/modules/<m>/{pages,components,lib}`.
2. Put endpoint calls in `lib/` using `@/shared/api`; types shared by 2+ modules go to `@/shared/types`.
3. Add strings to `@/shared/i18n` in **both** Arabic and English (RTL must work).
4. Build pages from `@/shared/ui` components.
5. Register the route (lazy-loaded) and nav entry in `src/app/`, guarded by role.
6. Add tests next to the code; run the gates in [TESTING](../TESTING.md).

## Database: hybrid strategy

| | PostgreSQL 16 | SQLite (WAL, tuned) |
|---|---|---|
| Use | Server / multi-branch / Docker deployment | Single-PC desktop and local development |
| Concurrency | Real multi-writer, `NUMERIC` money, `pg_trgm` search indexes | Single writer, WAL for concurrent readers |
| Tuning | Pooling, indexes via migrations | `journal_mode=WAL`, `synchronous=FULL` (env `PHARMACORE_SQLITE_SYNCHRONOUS`), busy timeout, FK enforcement on |

One SQLAlchemy model set and one Alembic history serve both; migrations guard dialect-specific steps. See
[database-load-and-search](database-load-and-search.md), [migrations](../migrations.md), and
[deployment-docker](../deployment-docker.md).

## Desktop: Electron sidecar

```mermaid
sequenceDiagram
    participant U as User
    participant E as Electron main
    participant B as Backend sidecar (pharmacore-engine.exe)
    participant D as SQLite WAL / LAN PG16
    U->>E: Launch app
    E->>B: Spawn on loopback (Local) or proxy (LAN)
    B->>D: Pre-flight --safe-upgrade backup + Alembic migrations
    B-->>E: /api/health OK
    E->>U: Serve SPA on loopback + hardware IPC bridge
    U->>E: Quit
    E->>B: Graceful shutdown
```

The desktop shell under `desktop/src/` is split into modular subsystems (`config`, `logging`, `sidecar`, `server`, `hardware`, `backup`, `updater`, `window`, `ipc`). Commercial Windows builds freeze the FastAPI backend via PyInstaller (`pharmacore-engine.exe`) inside an NSIS `.exe` installer so pharmacy PCs need zero Python or Node.js. In **Local Mode**, the sidecar runs on loopback with SQLite WAL under `%APPDATA%/PharmaCore ERP/data`; in **LAN Multi-POS Mode**, terminals proxy `/api/*` directly to a dedicated PostgreSQL 16 pharmacy server.

See the [Commercial desktop & hardware operations guide](../operations/desktop-guide.md) for packaging, LAN setup, 80mm/58mm silent thermal printing, ESC/POS cash drawer kick, GS1 2D barcode scanners, and `--safe-upgrade` recovery, plus [backup and restore](../restore-drill.md).

## التوجيه والـ Deep Links

الصفحة الحالية محفوظة في هاش العنوان (`#/pos`، `#/finance`) عن طريق `frontend/src/shared/lib/routeHash.ts`:

- فتح لينك أو عمل refresh بيرجع لنفس الصفحة بدل الـ dashboard.
- التنقل من القائمة بيستخدم `history.pushState`، فزرار الرجوع في المتصفح بيرجع للصفحة اللي قبلها.
- لينك لصفحة مش مسموحة لدور المستخدم بيتم تجاهله ويفضل على صفحته الحالية (نفس حارس الصلاحيات في `App.tsx`).
- تسجيل الخروج بيمسح الهاش، فالشخص اللي بعده على نفس الجهاز مش بيلاقي صفحة حد تاني.
