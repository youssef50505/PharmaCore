"""First-run setup wizard and demo-data handling (production readiness).

A fresh production deployment (PHARMACORE_DEMO_DATA=0, no PHARMACORE_ADMIN_PASSWORD) starts
empty: no branches, no users. The frontend reads GET /api/setup/state and, when needs_setup is
true, walks the owner through a wizard that POSTs /api/setup/bootstrap once: pharmacy name,
first branch, owner account, currency/tax and working hours. After that the endpoint locks
itself (409) forever.

POST /api/admin/reset-demo-data restores the demo dataset, and exists only while demo mode is
on (PHARMACORE_DEMO_DATA). On a real pharmacy database it answers 403 and does nothing.
"""
from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import require_roles
from app.models import User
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


# The machine itself. "testclient" is Starlette's in-process test client: a test has no network at all.
LOCAL_SETUP_CLIENTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def require_local_setup_client(request: Request) -> None:
    """First-run setup answers to the machine it runs on and to nobody else.

    Before the first account exists there is no identity to check, so the only checkable fact is where the call came
    from. A pharmacy installs PharmaCore on a LAN server: anyone who reaches it in the window between the process
    starting and the first account being created could otherwise upload a database file and replace the shop's data.
    The wizard runs in the browser on that same machine (or through the local desktop sidecar), so this costs nothing
    real. It is a mitigation, not a replacement for the setup token: a client that can reach the port over a tunnel
    still looks local to the socket."""
    host = (getattr(request.client, "host", "") or "").strip()
    if host not in LOCAL_SETUP_CLIENTS:
        raise ApiError(403, "setup_local_only",
                       "Setup runs on the machine PharmaCore is installed on. Open it there, not over the network.")


router = APIRouter()


@router.get("/api/setup/state", dependencies=[Depends(require_local_setup_client)])
def setup_state(db: Session = Depends(get_db)):
    """Public and cheap: the login page asks this before deciding to show the wizard."""
    return setup_state_view(db)


@router.post("/api/setup/bootstrap", dependencies=[Depends(require_local_setup_client)])
def setup_bootstrap(payload: SetupPayload, db: Session = Depends(get_db)):
    """One-shot initializer. Works exactly once: the first user row ends setup for good."""
    return bootstrap_setup(payload, db)


@router.post("/api/admin/reset-demo-data")
def reset_demo_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Wipe everything and reseed the demo dataset. Demo deployments only - on a real
    pharmacy database (demo mode off) this always refuses."""
    return reset_demo_data_flow(db, current_user)


@router.get("/api/setup/backups", dependencies=[Depends(require_local_setup_client)])
def setup_list_backups(db: Session = Depends(get_db)):
    """Snapshot files already on this machine, listed only while no account exists yet."""
    return setup_backups_view(db)


@router.post("/api/setup/restore-upload", dependencies=[Depends(require_local_setup_client)])
def setup_restore_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Store a backup file from the old machine, deep-checked before it is kept. Never overwrites."""
    return store_restore_upload(file, db)


@router.post("/api/setup/restore/{filename}", dependencies=[Depends(require_local_setup_client)])
def setup_restore(filename: str, payload: SetupRestoreConfirm, db: Session = Depends(get_db)):
    """First-run restore: replace the empty database with a backup, then end setup for good.
    Same typed-filename confirmation as the admin restore."""
    return restore_first_run(filename, payload, db)
