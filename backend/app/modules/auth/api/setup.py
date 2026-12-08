"""First-run setup wizard and demo-data handling (production readiness).

A fresh production deployment (PHARMACORE_DEMO_DATA=0, no PHARMACORE_ADMIN_PASSWORD) starts
empty: no branches, no users. The frontend reads GET /api/setup/state and, when needs_setup is
true, walks the owner through a wizard that POSTs /api/setup/bootstrap once: pharmacy name,
first branch, owner account, currency/tax and working hours. After that the endpoint locks
itself (409) forever.

POST /api/admin/reset-demo-data restores the demo dataset, and exists only while demo mode is
on (PHARMACORE_DEMO_DATA). On a real pharmacy database it answers 403 and does nothing.
"""
from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.auth.setup_token import require_setup_token
from app.modules.auth.setup_service import (
    SetupPayload,
    SetupRestoreConfirm,
    bootstrap_setup,
    reset_demo_data_flow,
    restore_first_run,
    setup_backups_view,
    setup_state_view,
    store_restore_upload,
)

router = APIRouter()


@router.get("/api/setup/state")
def setup_state(db: Session = Depends(get_db)):
    """Public and cheap: the login page asks this before deciding to show the wizard."""
    return setup_state_view(db)


@router.post("/api/setup/bootstrap", dependencies=[Depends(require_setup_token)])
def setup_bootstrap(payload: SetupPayload, db: Session = Depends(get_db)):
    """One-shot initializer. Works exactly once: the first user row ends setup for good.

    Needs the setup code printed in the server console (#1975): until the first account exists this route is open to
    the whole network, and it creates the owner."""
    return bootstrap_setup(payload, db)


@router.post("/api/admin/reset-demo-data")
def reset_demo_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Wipe everything and reseed the demo dataset. Demo deployments only - on a real
    pharmacy database (demo mode off) this always refuses."""
    return reset_demo_data_flow(db, current_user)


@router.get("/api/setup/backups", dependencies=[Depends(require_setup_token)])
def setup_list_backups(db: Session = Depends(get_db)):
    """Snapshot files already on this machine, listed only while no account exists yet.

    Behind the setup code too: the names alone tell a stranger what this machine holds and when it was last copied."""
    return setup_backups_view(db)


@router.post("/api/setup/restore-upload", dependencies=[Depends(require_setup_token)])
def setup_restore_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Store a backup file from the old machine, deep-checked before it is kept. Never overwrites."""
    return store_restore_upload(file, db)


@router.post("/api/setup/restore/{filename}", dependencies=[Depends(require_setup_token)])
def setup_restore(filename: str, payload: SetupRestoreConfirm, db: Session = Depends(get_db)):
    """First-run restore: replace the empty database with a backup, then end setup for good.
    Same typed-filename confirmation as the admin restore."""
    return restore_first_run(filename, payload, db)
