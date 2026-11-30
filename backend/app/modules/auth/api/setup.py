"""First-run setup wizard and demo-data handling (production readiness).

A fresh production deployment (PHARMACORE_DEMO_DATA=0, no PHARMACORE_ADMIN_PASSWORD) starts
empty: no branches, no users. The frontend reads GET /api/setup/state and, when needs_setup is
true, walks the owner through a wizard that POSTs /api/setup/bootstrap once: pharmacy name,
first branch, owner account, currency/tax and working hours. After that the endpoint locks
itself (409) forever.

POST /api/admin/reset-demo-data restores the demo dataset, and exists only while demo mode is
on (PHARMACORE_DEMO_DATA). On a real pharmacy database it answers 403 and does nothing.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.modules.platform import seed as seed_mod
from app.core.errors import ApiError
from app.core.concurrency import advisory_write_lock
from app.core.database import WRITE_LOCK, Base, get_db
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
