import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from starlette.concurrency import run_in_threadpool

from .backups import run_scheduled_backup_if_due
from .errors import AUTH_ERROR_RESPONSES, register_error_handlers
from .requestctx import RequestContextMiddleware, current_request_id
from .database import IS_SQLITE, Base, SessionLocal, engine
from .attribution import SessionAttributionMiddleware
from .idempotency import IdempotencyMiddleware
from .routers import advances, attendance, attendance_report, audit, backup_api, branches, core, finance_api, leaves, notifications, reports, settings_api, users, operations, owner_kpi, quick_switch, rota, session_hours, sessions_api, setup, shifts
from .routers import daily_closing, data_export as data_export_router, system_status as system_status_router
from .routers import report_extras, returns, clinical_api, shortages, einvoice_api
from .security import branch_scope
from .config_checks import blocking_config_errors, deployment_warnings, strict_enabled
from .envvars import env_int
from .logging_setup import configure_logging
from .system_status import record_server_error
from .seed import _demo_enabled, seed_database

BACKUP_SCHEDULER_TICK_SECONDS = 900

configure_logging()
logger = logging.getLogger("pharmacore")


async def _backup_scheduler():
    """Periodic tick for scheduled backups. The due-check itself lives in app.backups
    so tests can call it directly; this loop only wakes it up."""
    while True:
        await asyncio.sleep(BACKUP_SCHEDULER_TICK_SECONDS)
        try:
            await run_in_threadpool(run_scheduled_backup_if_due)
        except Exception:
            logger.exception("scheduled backup tick failed")  # a failed tick never kills the scheduler


SESSION_SWEEP_SECONDS = env_int("PHARMACORE_SESSION_SWEEP_SECONDS", 60, minimum=0)


async def _session_sweeper():
    """Closes idle and forgotten work sessions on a timer (shared-device mode only does work)."""
    from .sessions import run_sweep_once
    while True:
        await asyncio.sleep(SESSION_SWEEP_SECONDS)
        try:
            await run_in_threadpool(run_sweep_once)
        except Exception:
            logger.exception("session sweep tick failed")  # never kills the loop


def _ensure_bonus_unique_index():
    """Existing databases made before the constraint: add the unique index, but never fail startup or
    touch data. If duplicate (employee, month) bonus rows exist, log it and leave the index for the
    migration, which aborts with a clear message (see docs/migrations.md)."""
    insp = inspect(engine)
    if "payroll_bonuses" not in insp.get_table_names():
        return
    if any(i["name"] == "uq_payroll_bonus_user_month" for i in insp.get_indexes("payroll_bonuses")):
        return
    with engine.begin() as conn:
        dups = conn.execute(text("SELECT COUNT(*) FROM (SELECT 1 FROM payroll_bonuses GROUP BY user_id, month HAVING COUNT(*) > 1) d")).scalar()
        if dups:
            logger.error("payroll_bonuses has %s duplicate (user, month) groups: unique index NOT created. Fix them, then restart.", dups)
            return
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_payroll_bonus_user_month ON payroll_bonuses (user_id, month)"))


def _apply_safe_sqlite_migrations():
    """Add newly introduced columns on existing databases (SQLite or Postgres) without losing data."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    wanted = {
        "medicine_batches": [("selling_price", "FLOAT"), ("purchase_order_id", "INTEGER"), ("loose_units", "INTEGER NOT NULL DEFAULT 0")],
        "sales": [("idempotency_key", "VARCHAR(120)"), ("wallet_fee", "FLOAT DEFAULT 0"), ("customer_name", "VARCHAR(140) DEFAULT ''"), ("customer_phone", "VARCHAR(40) DEFAULT ''"), ("customer_address", "VARCHAR(255) DEFAULT ''"), ("order_type", "VARCHAR(20) DEFAULT 'pickup'"), ("driver_id", "INTEGER"), ("driver_name", "VARCHAR(140) DEFAULT ''"), ("session_id", "INTEGER"), ("eta_uuid", "VARCHAR(80) DEFAULT ''"), ("eta_status", "VARCHAR(20) DEFAULT 'pending_config'")],
        "shifts": [("difference_reason", "VARCHAR(255) DEFAULT ''"), ("reopened_by", "INTEGER"), ("reopened_at", "TIMESTAMP"), ("reopen_reason", "VARCHAR(255) DEFAULT ''"), ("opened_session_id", "INTEGER"), ("closed_session_id", "INTEGER")],
        "expenses": [("session_id", "INTEGER")],
        "supplier_payments": [("session_id", "INTEGER"), ("branch_id", "INTEGER")],
        "stock_movements": [("session_id", "INTEGER")],
        "audit_logs": [("session_id", "INTEGER"), ("branch_id", "INTEGER")],
        "attendance": [("source", "VARCHAR(12) DEFAULT 'manual'"), ("session_id", "INTEGER")],
        "sale_items": [("unit", "VARCHAR(10) DEFAULT 'box'")],
        "leaves": [("hours", "FLOAT")],
        "medicines": [("strips_per_box", "INTEGER DEFAULT 1"), ("tablets_per_strip", "INTEGER DEFAULT 1"), ("egs_tax_code", "VARCHAR(60) DEFAULT ''")],
        "users": [("perm_allow", "TEXT DEFAULT '[]'"), ("perm_deny", "TEXT DEFAULT '[]'"), ("weekly_off", "VARCHAR(40) DEFAULT 'Friday'"), ("token_version", "INTEGER NOT NULL DEFAULT 0"), ("overtime_limit_hours", "FLOAT"), ("overtime_multiplier", "FLOAT"), ("pin_hash", "VARCHAR(255) DEFAULT ''"), ("pin_set_at", "TIMESTAMP"), ("hire_date", "DATE"), ("termination_date", "DATE"), ("contract_type", "VARCHAR(30) DEFAULT ''"), ("contract_end_date", "DATE"), ("contract_notes", "VARCHAR(500) DEFAULT ''"), ("previous_role", "VARCHAR(30)")],
    }
    # Indexes for the report/list queries. CREATE INDEX IF NOT EXISTS works on SQLite and
    # Postgres, so this is safe to run at every startup on old and new databases alike.
    wanted_indexes = {
        "sales": [
            ("ix_sales_cashier_id", "cashier_id"),
            ("ix_sales_status", "status"),
            ("ix_sales_branch_status_created", "branch_id, status, created_at"),
            ("ix_sales_eta_uuid", "eta_uuid"),
        ],
        "sale_items": [("ix_sale_items_sale_id", "sale_id")],
        "attendance": [("ix_attendance_user_date", "user_id, work_date")],
        "audit_logs": [("ix_audit_logs_action", "action")],
        "expenses": [("ix_expenses_branch_id", "branch_id")],
        "leaves": [("ix_leaves_user_id", "user_id")],
        "purchase_order_items": [("ix_po_items_po_id", "purchase_order_id")],
        "medicine_batches": [("ix_batches_branch_status_expiry", "branch_id, status, expiry_date")],
        "medicines": [("ix_medicines_ingredient_strength", "active_ingredient, strength")],
    }
    fresh_units = False
    with engine.begin() as conn:
        for table, cols_wanted in wanted.items():
            if table not in tables:
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols_wanted:
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN " + ("" if IS_SQLITE else "IF NOT EXISTS ") + f"{name} {ddl}"))
                    if table == "sales" and name == "idempotency_key":
                        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_sales_idempotency_key ON sales (idempotency_key)"))
                    if table == "medicines" and name == "tablets_per_strip":
                        fresh_units = True
        for table, idxs in wanted_indexes.items():
            if table not in tables:
                continue
            for idx_name, cols in idxs:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table} ({cols})"))
        if fresh_units:
            # First time only: read "24 Capsules" style package sizes as tablets per box. Strips stay 1 until a pharmacist sets them.
            import re
            rows = conn.execute(text("SELECT id, package_size, dosage_form FROM medicines")).fetchall()
            for rid, size, form in rows:
                mt = re.match(r"\s*(\d+)\s*(tab|cap|lozen|sach)", (size or ""), re.I)
                if mt and int(mt.group(1)) > 1:
                    conn.execute(text("UPDATE medicines SET tablets_per_strip = :n, strips_per_box = 1 WHERE id = :i"), {"n": int(mt.group(1)), "i": rid})


def _merge_old_roles():
    """Fold retired roles into their replacements (MERGED_ROLES in permissions.py).

    The old role is kept in users.previous_role so the merge can be reversed with:
        UPDATE users SET role = previous_role, previous_role = NULL
        WHERE previous_role IN ('cashier', 'shift_manager', 'inventory_manager');
    """
    if "users" not in set(inspect(engine).get_table_names()):
        return
    from .permissions import MERGED_ROLES
    cols = {c["name"] for c in inspect(engine).get_columns("users")}
    with engine.begin() as conn:
        for old, new in MERGED_ROLES.items():
            if "previous_role" in cols:
                conn.execute(text("UPDATE users SET previous_role = role, role = :new WHERE role = :old"), {"old": old, "new": new})
            else:
                conn.execute(text("UPDATE users SET role = :new WHERE role = :old"), {"old": old, "new": new})


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = blocking_config_errors(
        IS_SQLITE, _demo_enabled(), os.getenv("PHARMACORE_SECRET_KEY", ""), os.getenv("PHARMACORE_ADMIN_PASSWORD", ""),
        os.getenv("PHARMACORE_LOG_LEVEL", ""), strict_enabled(os.getenv("PHARMACORE_STRICT_CONFIG")),
    )
    if problems:
        for p_ in problems:
            logger.error("CONFIG ERROR: %s", p_)
        raise RuntimeError("Refusing to start (PHARMACORE_STRICT_CONFIG=1): " + " | ".join(problems))
    Base.metadata.create_all(bind=engine)
    _apply_safe_sqlite_migrations()
    _ensure_bonus_unique_index()
    _merge_old_roles()
    try:
        from .backups import cleanup_stale_temp_files
        cleanup_stale_temp_files()
    except Exception:
        logger.warning("could not clean old backup temp files", exc_info=True)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    logger.info(
        "PharmaCore starting: db=%s demo_data=%s cors_origins=%d backup_scheduler=%s",
        "sqlite" if IS_SQLITE else "postgresql",
        os.getenv("PHARMACORE_DEMO_DATA", "1"),
        len(allowed_origins),
        "on",
    )
    for warning in deployment_warnings(IS_SQLITE, _demo_enabled(), allowed_origins):
        logger.warning("CONFIG WARNING: %s", warning)
    scheduler = asyncio.create_task(_backup_scheduler())  # self-gating: PostgreSQL needs pg_dump installed
    sweeper = asyncio.create_task(_session_sweeper()) if SESSION_SWEEP_SECONDS > 0 else None
    try:
        yield
    finally:
        # Graceful shutdown: stop the background loops, wait for them to actually finish (a backup
        # tick running in a worker thread is not abandoned half way by the cancel), then release
        # every pooled database connection.
        background = [t for t in (scheduler, sweeper) if t]
        for task in background:
            task.cancel()
        if background:
            await asyncio.gather(*background, return_exceptions=True)
        engine.dispose()
        logger.info("PharmaCore stopped cleanly")


app = FastAPI(
    title="PharmaCore — Complete Pharmacy Management System API",
    version="1.0.1",
    lifespan=lifespan,
)

allowed_origins_env = os.getenv(
    "PHARMACORE_CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
)
allowed_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]

app.add_middleware(IdempotencyMiddleware)  # inside the attribution check: a stale screen is refused first
app.add_middleware(SessionAttributionMiddleware)
# CORS wraps the two middlewares above: their early answers (409 active_user_mismatch, 422/409 idempotency)
# must carry the CORS headers too, or a cross-origin browser cannot read them.
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)

app.add_middleware(RequestContextMiddleware)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Baseline browser protections on every response, errors included."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response

app.include_router(core.router, dependencies=[Depends(branch_scope)])
app.include_router(operations.router, dependencies=[Depends(branch_scope)])
app.include_router(finance_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(users.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(attendance.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(reports.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(notifications.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(branches.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(audit.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(backup_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(settings_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(system_status_router.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(data_export_router.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(returns.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(shifts.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(daily_closing.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(report_extras.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(attendance_report.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(sessions_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(leaves.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(advances.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(rota.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(quick_switch.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(session_hours.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(owner_kpi.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(clinical_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(shortages.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
app.include_router(einvoice_api.router, dependencies=[Depends(branch_scope)], responses=AUTH_ERROR_RESPONSES)
# Public first-run wizard + demo reset: no auth, no branch scope (there is no user yet).
app.include_router(setup.router)


register_error_handlers(app)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Every API error answers JSON. The traceback goes to the server log, never to the client."""
    logger.exception("unhandled error on %s %s rid=%s", request.method, request.url.path, current_request_id())
    record_server_error(request.method, request.url.path, current_request_id(), exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "حصلت خطأ في السيرفر. حاول تاني. (Internal server error)", "request_id": current_request_id()},
    )


@app.get(
    "/api/health",
    responses={
        503: {"description": "The database is unreachable; the process is up but cannot serve data."},
    },
)
def health():
    """Liveness + a real database check, so a broken DB cannot hide behind a static 200."""
    from sqlalchemy import text

    try:
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
        finally:
            db.close()
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unreachable", "system": "PharmaCore v1.0.1"},
        )
    return {"status": "ok", "database": "ok", "system": "PharmaCore v1.0.1", "mode": "pharmacy-management-v1"}


