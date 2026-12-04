"""First-run setup wizard and demo-data handling (production readiness).

A fresh production deployment (PHARMACORE_DEMO_DATA=0, no PHARMACORE_ADMIN_PASSWORD) starts
empty: no branches, no users. The frontend reads GET /api/setup/state and, when needs_setup is
true, walks the owner through a wizard that POSTs /api/setup/bootstrap once: pharmacy name,
first branch, owner account, currency/tax and working hours. After that the endpoint locks
itself (409) forever.

POST /api/admin/reset-demo-data restores the demo dataset, and exists only while demo mode is
on (PHARMACORE_DEMO_DATA). On a real pharmacy database it answers 403 and does nothing.
"""
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, UploadFile, File
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.modules.platform import seed as seed_mod
from app.core.errors import ApiError
from app.core.concurrency import advisory_write_lock
from app.core import clock
import app.core.database as _dbm
from app.core.database import SessionLocal, WRITE_LOCK, Base, get_db
from app.modules.platform.backups import ENC_SUFFIX, backup_kind, inspect_backup, list_backup_files
from app.modules.platform.api.backup_api import restore_snapshot_file, upgrade_restored_schema, _schema_behind
from app.models import Branch, SystemSetting, User
from app.core.security import hash_password, log_audit, require_roles
from app.modules.platform.settings_rules import validate_settings

router = APIRouter()

SETUP_LOCK_KEY = 0x53455455  # "SETU"


class SetupPayload(BaseModel):
    pharmacy_name_ar: str = Field(min_length=1, max_length=120)
    pharmacy_name_en: str = Field(min_length=1, max_length=120)
    branch_name_ar: str = Field(min_length=1, max_length=120)
    branch_name_en: str = Field(min_length=1, max_length=120)
    owner_username: str = Field(min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9_.-]+$")
    owner_full_name_ar: str = Field(min_length=1, max_length=120)
    owner_full_name_en: str = Field(min_length=1, max_length=120)
    owner_password: str = Field(min_length=8, max_length=120)
    currency: str = Field(default="EGP", max_length=5)
    currency_symbol_ar: str = Field(default="ج.م", max_length=10)
    tax_rate: str = Field(default="0", max_length=10)
    working_hours: str = Field(default="", max_length=60)

    @field_validator("branch_name_ar", "branch_name_en", "owner_full_name_ar", "owner_full_name_en")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("cannot be empty")
        return v


@router.get("/api/setup/state")
def setup_state(db: Session = Depends(get_db)):
    """Public and cheap: the login page asks this before deciding to show the wizard."""
    return {"needs_setup": db.query(User).count() == 0, "demo_mode": seed_mod._demo_enabled()}


@router.post("/api/setup/bootstrap")
def setup_bootstrap(payload: SetupPayload, db: Session = Depends(get_db)):
    """One-shot initializer. Works exactly once: the first user row ends setup for good."""
    # Two workers on PostgreSQL must not both pass the "no users yet" check: take the database-wide lock.
    with advisory_write_lock(db, SETUP_LOCK_KEY):
        if db.query(User).count() > 0:
            raise ApiError(409, "setup_already_done", "setup_already_done")
        clean, errors = validate_settings({
            "pharmacy_name_ar": payload.pharmacy_name_ar,
            "pharmacy_name_en": payload.pharmacy_name_en,
            "currency": payload.currency,
            "currency_symbol_ar": payload.currency_symbol_ar,
            "tax_rate": payload.tax_rate,
            "working_hours": payload.working_hours,
        })
        if errors:
            detail = "; ".join(f"{k}: {msg}" for k, msg in errors.items())
            raise ApiError(422, "settings_invalid", f"Invalid settings. {detail}")
        branch = Branch(name_en=payload.branch_name_en, name_ar=payload.branch_name_ar,
                        code="BR-MAIN-01", is_main=True)
        db.add(branch)
        db.flush()
        owner = User(
            username=payload.owner_username.strip(),
            full_name_en=payload.owner_full_name_en,
            full_name_ar=payload.owner_full_name_ar,
            password_hash=hash_password(payload.owner_password),
            role="admin",
            branch_id=branch.id,
        )
        db.add(owner)
        for k, v in clean.items():
            db.add(SystemSetting(key=k, value=v))
        db.flush()
        log_audit(db, "SETUP_COMPLETED", "settings",
                  details=f"first-run wizard: branch '{branch.name_en}', owner '{owner.username}'", user=owner)
        db.commit()
    return {"status": "ok"}


@router.post("/api/admin/reset-demo-data")
def reset_demo_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Wipe everything and reseed the demo dataset. Demo deployments only - on a real
    pharmacy database (demo mode off) this always refuses."""
    if not seed_mod._demo_enabled():
        raise ApiError(403, "demo_reset_unavailable", "demo_reset_unavailable")
    actor_name = current_user.username
    with WRITE_LOCK:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()
        seed_mod.seed_database(db)
        # the wipe deleted current_user's row; after commit the ORM instance is expired and
        # re-seeding gives the admin a NEW id on PostgreSQL (sqlite may silently reuse the
        # rowid), so refreshing it raises ObjectDeletedError. Log as the re-seeded counterpart.
        actor = db.query(User).filter_by(username=actor_name).first()
        log_audit(db, "DEMO_DATA_RESET", "settings", details="demo dataset restored", user=actor, username=actor_name)
        db.commit()
    return {"status": "ok"}


# ---- First-run restore: bring a backup from the old machine instead of starting empty ----
# Every endpoint here locks itself (409 setup_already_done) the moment any user row exists,
# same as /api/setup/bootstrap, so the pre-auth restore window closes with setup.
MAX_RESTORE_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB


def _setup_open(db: Session) -> None:
    if db.query(User).count() > 0:
        raise ApiError(409, "setup_already_done", "setup_already_done")


class SetupRestoreConfirm(BaseModel):
    """Restoring replaces the whole database, so the client must send the exact filename back."""
    confirm: str = ""


@router.get("/api/setup/backups")
def setup_list_backups(db: Session = Depends(get_db)):
    """Snapshot files already on this machine, listed only while no account exists yet."""
    _setup_open(db)
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "created_at": clock.from_timestamp(f.stat().st_mtime).isoformat(),
        }
        for f in list_backup_files()
    ]


@router.post("/api/setup/restore-upload")
def setup_restore_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Store a backup file from the old machine, deep-checked before it is kept. Never overwrites."""
    _setup_open(db)
    name = Path(file.filename or "").name
    kind = backup_kind(name)
    if kind is None:
        raise ApiError(400, "unsupported_backup", "Upload a PharmaCore backup file (.db or .dump, optionally encrypted .enc).")
    # Stored under a fresh name with a timestamp: an upload can never replace an existing backup.
    # The suffix comes from the detected kind (a fixed allowlist), never from the uploaded name.
    suffix = kind + (ENC_SUFFIX if name.endswith(ENC_SUFFIX) else "")
    dest = _dbm.BACKUP_DIR / f"first_run_upload_{clock.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}{suffix}"
    written = 0
    try:
        with dest.open("xb") as out:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_RESTORE_UPLOAD_BYTES:
                    raise ApiError(413, "backup_too_large", "The backup file is larger than 2 GB.")
                out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    try:
        report = inspect_backup(dest)
    except ValueError as exc:
        dest.unlink(missing_ok=True)
        raise ApiError(400, "backup_invalid", str(exc))
    return {"filename": dest.name, **report}


@router.post("/api/setup/restore/{filename}")
def setup_restore(filename: str, payload: SetupRestoreConfirm, db: Session = Depends(get_db)):
    """First-run restore: replace the empty database with a backup, then end setup for good.
    Same typed-filename confirmation as the admin restore."""
    safe_name = Path(filename).name
    if not payload or payload.confirm != safe_name:
        raise ApiError(
            409, "confirmation_required",
            f'confirmation_required: restoring replaces the whole database. Send {{"confirm": "{safe_name}"}} to proceed.',
        )
    with advisory_write_lock(db, SETUP_LOCK_KEY):
        _setup_open(db)
        safety_path = restore_snapshot_file(db, safe_name)
    # End every session inside the restored database and audit there, as the admin restore does.
    fresh = SessionLocal()
    try:
        try:
            fresh.execute(User.__table__.update().values(token_version=User.__table__.c.token_version + 1))
        except Exception:
            fresh.rollback()
        log_audit(fresh, "DATABASE_RESTORED", "system", safe_name,
                  f"first-run restore of {safe_name}; previous (empty) database kept as {safety_path.name}",
                  username="setup", severity="critical")
        fresh.commit()
    finally:
        fresh.close()
    # The uploaded snapshot may come from an older build: bring it up to this code before anyone signs in.
    upgraded, note = upgrade_restored_schema()
    return {
        "status": "restored",
        "filename": safe_name,
        "safety_backup": safety_path.name,
        "schema_needs_upgrade": _schema_behind(),
        "schema_upgraded": upgraded,
        "schema_note": note,
    }
