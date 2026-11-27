"""Owner-facing diagnostics bundle: one JSON document to attach to a support request.

Allowlist only. Config values come from a fixed list of PHARMACORE_* names: secrets (secret key, admin password,
backup key, database URL) are reported as "set" / "not set" and never their value. No customer, staff, sales or
medicine data is included, only counts, ids and request ids. Read-only."""
import os
import platform
import sys
from datetime import timedelta
from importlib import metadata

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import database as _dbm
from app.modules.platform.integrity import build_report
from app.models import AuditLog, Branch, User
from app.modules.platform.system_status import SERVER_ERROR_ACTION, build_status
from app.core import clock

# Shown with their value: none of these can hold a secret.
PLAIN_FLAGS = (
    "PHARMACORE_DEMO_DATA", "PHARMACORE_STRICT_CONFIG", "PHARMACORE_LOG_LEVEL", "PHARMACORE_LOG_FORMAT",
    "PHARMACORE_SESSION_SWEEP_SECONDS", "PHARMACORE_DB_POOL_SIZE", "PHARMACORE_DB_MAX_OVERFLOW",
    "PHARMACORE_DB_POOL_TIMEOUT", "PHARMACORE_DB_POOL_RECYCLE", "PHARMACORE_DB_CONNECT_TIMEOUT",
)
# Shown only as set / not set.
SECRET_FLAGS = ("PHARMACORE_SECRET_KEY", "PHARMACORE_ADMIN_PASSWORD", "PHARMACORE_BACKUP_KEY", "DATABASE_URL")
PACKAGES = ("fastapi", "starlette", "pydantic", "SQLAlchemy", "alembic", "uvicorn", "psycopg2-binary")
RECENT_ERRORS = 20


def _versions(app_version: str) -> dict:
    pk = {}
    for name in PACKAGES:
        try:
            pk[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pk[name] = None
    return {"app": app_version, "python": sys.version.split()[0], "platform": platform.platform(), "packages": pk}


def _config(cors_origins: list[str]) -> dict:
    return {
        "flags": {n: os.getenv(n) for n in PLAIN_FLAGS if os.getenv(n) is not None},
        "secrets": {n: ("set" if (os.getenv(n) or "").strip() else "not set") for n in SECRET_FLAGS},
        "cors_origins": cors_origins,
    }


def _recent_errors(db: Session) -> list[dict]:
    rows = (db.query(AuditLog).filter(AuditLog.action == SERVER_ERROR_ACTION)
            .order_by(AuditLog.id.desc()).limit(RECENT_ERRORS).all())
    return [{"at": r.created_at.isoformat(timespec="seconds") if r.created_at else None,
             "request_id": r.entity_id, "what": r.details} for r in rows]


def _counts(db: Session) -> dict:
    since = clock.now() - timedelta(hours=24)
    return {
        "users": db.query(func.count(User.id)).scalar() or 0,
        "active_users": db.query(func.count(User.id)).filter(User.is_active.is_(True)).scalar() or 0,
        "branches": db.query(func.count(Branch.id)).scalar() or 0,
        "audit_rows_24h": db.query(func.count(AuditLog.id)).filter(AuditLog.created_at >= since).scalar() or 0,
    }


def _integrity_summary(db: Session) -> dict:
    r = build_report(db)
    return {
        "checks_run": r["checks_run"], "errors": r["errors"], "warnings": r["warnings"],
        "findings": [{"key": x["key"], "severity": x["severity"], "count": x["count"]} for x in r["results"] if x["count"]],
    }


def build_bundle(db: Session, app_version: str, cors_origins: list[str]) -> dict:
    status = build_status(db)
    return {
        "bundle": "pharmacore-diagnostics",
        "generated_at": clock.now().isoformat(timespec="seconds"),
        "note": "No passwords, keys, database URL, customer or sales data. Safe to send to support.",
        "versions": _versions(app_version),
        "config": _config(cors_origins),
        "database": {**status["database"], "dialect": _dbm.engine.dialect.name},
        "migrations": status["migrations"],
        "last_backup": status["last_backup"],
        "errors_24h": status["errors"],
        "recent_server_errors": _recent_errors(db),
        "counts": _counts(db),
        "integrity": _integrity_summary(db),
    }
