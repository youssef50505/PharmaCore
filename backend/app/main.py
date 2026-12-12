import asyncio
import json
import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from app.modules.platform.alerts import SCAN_EVERY_SECONDS
from app.modules.platform.backups import run_scheduled_backup_if_due
from app.modules.platform.license_guard import LicenseGuardMiddleware
from app.core.errors import AUTH_ERROR_RESPONSES, error_body, register_error_handlers
from app.core.requestctx import RequestContextMiddleware, current_request_id
from app.core.concurrency import bootstrap_lock
from app.core.database import IS_SQLITE, Base, SessionLocal, engine
from app.core.db_availability import DISK_FULL_BODY, RETRY_AFTER_SECONDS, UNAVAILABLE_BODY, is_database_unavailable, is_disk_full
from app.core.db_startup import wait_for_database
from app.core.attribution import SessionAttributionMiddleware
from app.core.idempotency import IdempotencyMiddleware
from app.core.json_money import ExactJSONResponse
from app.api.router_registry import register_routers
from app.core.schema_guard import assert_schema_current
from app.core.monitoring import capture_client_error, capture_exception, init_monitoring, is_enabled as error_reporting_on
from app.core.config_checks import admin_password_problem, api_docs_enabled, blocking_config_errors, deployment_warnings, secret_key_problem, strict_enabled
from app.core.envvars import env_int
from app.core.logging_setup import configure_logging
from app.modules.platform.system_status import record_server_error
from app.modules.platform.seed import _demo_enabled, demo_data_state, demo_seed_notice, seed_database

BACKUP_SCHEDULER_TICK_SECONDS = 900

configure_logging()
logger = logging.getLogger("pharmacore")


async def _backup_scheduler():
    """Periodic tick for scheduled backups. The due-check itself lives in app.modules.platform.backups
    so tests can call it directly; this loop only wakes it up."""
    while True:
        await asyncio.sleep(BACKUP_SCHEDULER_TICK_SECONDS)
        try:
            await run_in_threadpool(run_scheduled_backup_if_due)
        except Exception:
            logger.exception("scheduled backup tick failed")  # a failed tick never kills the scheduler


SESSION_SWEEP_SECONDS = env_int("PHARMACORE_SESSION_SWEEP_SECONDS", 60, minimum=0)
ETA_WORKER_SECONDS = env_int("PHARMACORE_ETA_INTERVAL_SECONDS", 60, minimum=0)


async def _session_sweeper():
    """Closes idle and forgotten work sessions on a timer (shared-device mode only does work)."""
    from app.modules.auth.sessions import run_sweep_once
    while True:
        await asyncio.sleep(SESSION_SWEEP_SECONDS)
        try:
            await run_in_threadpool(run_sweep_once)
        except Exception:
            logger.exception("session sweep tick failed")  # never kills the loop


async def _eta_worker():
    """Self-gating ETA e-receipt outbox tick (no-op unless eta_enabled=true and credentials are set)."""
    from app.modules.finance.einvoice_worker import run_cycle
    interval = max(5, ETA_WORKER_SECONDS)
    while True:
        await asyncio.sleep(interval)
        try:
            await run_in_threadpool(run_cycle)
        except Exception:
            logger.exception("ETA outbox tick failed")  # never kills the loop


HOUSEKEEPING_SECONDS = env_int("PHARMACORE_HOUSEKEEPING_SECONDS", 3600, minimum=0)


async def _housekeeping():
    """Hourly retention: drops notifications older than 90 days so the table cannot grow for years."""
    from app.modules.platform.alerts import prune_old_notifications
    while True:
        await asyncio.sleep(HOUSEKEEPING_SECONDS)
        try:
            await run_in_threadpool(prune_old_notifications)
        except Exception:
            logger.exception("housekeeping tick failed")  # never kills the loop


ALERT_SCAN_SECONDS = env_int("PHARMACORE_ALERT_SCAN_SECONDS", SCAN_EVERY_SECONDS, minimum=0)


async def _alert_scan():
    """The alert rules on their own tick (#2423).

    They used to run inside `GET /api/notifications`, which made the bell a write: a retried or prefetched GET created
    alerts, a read replica could not serve it, and two workers reading the same bell stored every alert once each. The
    scan is a job now, and the GET is a read. `scan_if_due` still throttles inside the process, so this tick is cheap
    when the previous scan was recent."""
    from app.modules.platform.alerts import scan_if_due

    def run() -> int:
        db = SessionLocal()
        try:
            return scan_if_due(db)
        finally:
            db.close()

    while True:
        await asyncio.sleep(ALERT_SCAN_SECONDS)
        try:
            await run_in_threadpool(run)
        except Exception:
            logger.exception("alert scan tick failed")  # never kills the loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = blocking_config_errors(
        IS_SQLITE, _demo_enabled(), secret_key_problem(os.getenv("PHARMACORE_SECRET_KEY", "")),
        admin_password_problem(os.getenv("PHARMACORE_ADMIN_PASSWORD", "")),
        os.getenv("PHARMACORE_LOG_LEVEL", ""), strict_enabled(os.getenv("PHARMACORE_STRICT_CONFIG")),
    )
    if problems:
        for p_ in problems:
            logger.error("CONFIG ERROR: %s", p_)
        raise RuntimeError("Refusing to start (PHARMACORE_STRICT_CONFIG=1): " + " | ".join(problems))
    if not IS_SQLITE:
        from anyio import to_thread
        from app.core.database import engine_options, worker_thread_budget

        o = engine_options(False)
        limiter = to_thread.current_default_thread_limiter()
        limiter.total_tokens = min(int(limiter.total_tokens), worker_thread_budget(o["pool_size"], o["max_overflow"]))
        logger.info("request threads capped at %d (pool %d + %d overflow) so the pool cannot deadlock", limiter.total_tokens, o["pool_size"], o["max_overflow"])
    await run_in_threadpool(wait_for_database, engine)  # PostgreSQL still booting: wait, do not exit
    with bootstrap_lock(engine):  # N uvicorn workers boot at once: take turns (LAN multi-POS server)
        Base.metadata.create_all(bind=engine)
        assert_schema_current()  # never alters the schema: `python -m app.safe_upgrade` does, see docs/migrations.md
        try:
            from app.modules.auth.setup_token import announce_setup_token
            announce_setup_token()  # the one-time code the owner needs to finish the first-run wizard (#1975)
        except Exception:  # noqa: BLE001 - a missing console line must never keep the server down
            logger.warning("could not announce the first-run setup code", exc_info=True)
        try:
            from app.modules.platform.backups import cleanup_stale_temp_files
            cleanup_stale_temp_files()
        except Exception:
            logger.warning("could not clean old backup temp files", exc_info=True)
        db = SessionLocal()
        try:
            seed_result = seed_database(db)
        finally:
            db.close()
    notice = demo_seed_notice(seed_result)
    if notice:  # the flag asked for demo data and the database already had some: say so, and say how to get it
        logger.warning(notice)
    logger.info(
        "PharmaCore starting: db=%s demo_data=%s cors_origins=%d backup_scheduler=%s",
        "sqlite" if IS_SQLITE else "postgresql",
        # what actually happened, not just the flag: an unset variable means demo data is off (#1563), and a flag
        # that was set but could not be honoured says so here instead of claiming the demo accounts exist
        demo_data_state(seed_result, _demo_enabled()),
        len(allowed_origins),
        "on",
    )
    for warning in deployment_warnings(IS_SQLITE, _demo_enabled(), allowed_origins):
        logger.warning("CONFIG WARNING: %s", warning)
    scheduler = asyncio.create_task(_backup_scheduler())  # self-gating: PostgreSQL needs pg_dump installed
    sweeper = asyncio.create_task(_session_sweeper()) if SESSION_SWEEP_SECONDS > 0 else None
    eta_worker = asyncio.create_task(_eta_worker()) if ETA_WORKER_SECONDS > 0 else None
    housekeeper = asyncio.create_task(_housekeeping()) if HOUSEKEEPING_SECONDS > 0 else None
    alert_scanner = asyncio.create_task(_alert_scan()) if ALERT_SCAN_SECONDS > 0 else None
    try:
        yield
    finally:
        # Graceful shutdown: stop the background loops, wait for them to actually finish (a backup
        # tick running in a worker thread is not abandoned half way by the cancel), then release
        # every pooled database connection.
        background = [t for t in (scheduler, sweeper, eta_worker, housekeeper, alert_scanner) if t]
        for task in background:
            task.cancel()
        if background:
            await asyncio.gather(*background, return_exceptions=True)
        engine.dispose()
        logger.info("PharmaCore stopped cleanly")


# The interactive API pages list every endpoint; they stay on for development and are off in production
# (PHARMACORE_STRICT_CONFIG=1) unless PHARMACORE_API_DOCS=1 turns them back on.
_docs_on = api_docs_enabled(os.getenv("PHARMACORE_API_DOCS"), os.getenv("PHARMACORE_STRICT_CONFIG"))
app = FastAPI(
    title="PharmaCore — Complete Pharmacy Management System API",
    version="2.0.14",
    lifespan=lifespan,
    docs_url="/docs" if _docs_on else None,
    redoc_url="/redoc" if _docs_on else None,
    openapi_url="/openapi.json" if _docs_on else None,
    default_response_class=ExactJSONResponse,
)
init_monitoring(app.version)  # opt-in: does nothing unless PHARMACORE_SENTRY_DSN is set (docs/monitoring-sentry.md)

allowed_origins_env = os.getenv(
    "PHARMACORE_CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
)
allowed_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]

class CatchAllMiddleware:
    """Turn an unhandled exception into the JSON 500 from INSIDE the request-id, CORS and security
    layers. Starlette's own catch-all sits outside every middleware, so its 500 had no request_id
    (the context variable was already reset), no X-Request-ID and no CORS headers: a browser could
    not even read the error body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = [False]

        async def tracked_send(message):
            if message["type"] == "http.response.start":
                started[0] = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception as exc:
            if started[0]:
                raise  # the answer is already on the wire; nothing sensible left to send
            response = await unhandled_exception_handler(Request(scope, receive), exc)
            await response(scope, receive, send)


app.add_middleware(CatchAllMiddleware)  # innermost: its 500 still passes through the layers below
app.add_middleware(IdempotencyMiddleware)  # inside the attribution check: a stale screen is refused first
app.add_middleware(SessionAttributionMiddleware)
app.add_middleware(LicenseGuardMiddleware)  # read-only when PHARMACORE_LICENSE_MODE=enforce and the license lapsed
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
    if request.url.path.startswith("/api/"):
        # pharmacy figures and staff data must never sit in a browser, proxy or CDN cache (shared PCs)
        response.headers.setdefault("Cache-Control", "no-store")
    return response

register_routers(app)


register_error_handlers(app)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Every API error answers JSON. The traceback goes to the server log, never to the client."""
    if is_database_unavailable(exc):
        logger.error("database unavailable on %s %s rid=%s: %s", request.method, request.url.path, current_request_id(), type(exc).__name__)
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
            content=error_body(503, UNAVAILABLE_BODY["detail"], UNAVAILABLE_BODY["code"]),
        )
    if is_disk_full(exc):
        # 507 Insufficient Storage (RFC 4918): no Retry-After, because waiting does not help until space is freed
        logger.error("disk full on %s %s rid=%s: %s", request.method, request.url.path, current_request_id(), type(exc).__name__)
        return JSONResponse(status_code=507, content=error_body(507, DISK_FULL_BODY["detail"], DISK_FULL_BODY["code"]))
    logger.exception("unhandled error on %s %s rid=%s", request.method, request.url.path, current_request_id())
    record_server_error(request.method, request.url.path, current_request_id(), exc)
    capture_exception(exc)
    return JSONResponse(
        status_code=500,
        content=error_body(500, "حصل خطأ في السيرفر. حاول تاني. (Internal server error)", "internal_error"),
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
            content={"status": "degraded", "database": "unreachable", "system": f"PharmaCore v{app.version}",
                     "version": app.version},
        )
    # `version` is the same number on its own: `system` is a sentence, and a client that has to parse a sentence to
    # learn which build it is talking to breaks the moment the wording changes (#2315 follow-up).
    return {"status": "ok", "database": "ok", "system": f"PharmaCore v{app.version}", "version": app.version,
            "mode": "pharmacy-management-v1"}


# A crash in the page itself. Small, bounded, and only useful while error reporting is on.
CLIENT_REPORT_WINDOW_SECONDS = 60.0
CLIENT_REPORT_LIMIT = 30
CLIENT_REPORT_MAX_BYTES = 16 * 1024
_client_reports: deque[float] = deque()


@app.post("/api/monitoring/client-event", status_code=204)
async def monitoring_client_event(request: Request):
    """Takes a crash report from the page (a blank screen, a failed render) and forwards it scrubbed.

    Open on purpose: the page can crash on the login screen, before anyone has a token. Nothing is stored, the
    payload is size-capped and rate-limited, and with error reporting off this answers 204 without looking at it.
    """
    if not error_reporting_on():
        return Response(status_code=204)
    now = time.monotonic()
    while _client_reports and now - _client_reports[0] > CLIENT_REPORT_WINDOW_SECONDS:
        _client_reports.popleft()
    if len(_client_reports) >= CLIENT_REPORT_LIMIT:
        return Response(status_code=429, headers={"Retry-After": str(int(CLIENT_REPORT_WINDOW_SECONDS))})
    _client_reports.append(now)
    body = await request.body()
    if len(body) > CLIENT_REPORT_MAX_BYTES:
        return Response(status_code=413)
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        return Response(status_code=204)
    if isinstance(payload, dict):
        capture_client_error(
            exc_type=payload.get("type"),
            frames=payload.get("frames"),
            route=payload.get("route"),
            level=payload.get("level"),
        )
    return Response(status_code=204)


