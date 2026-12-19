"""System health, diagnostics bundle and first-day checklist, below the admin router.

Moved verbatim from platform/api/system_status_router.py; the router keeps the routes and their docstrings.
"""
import json
import os
from pathlib import Path
from uuid import uuid4

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core import clock
from app.core.security import log_audit
from app.models import User
from app.modules.platform.diagnostics import build_bundle


INBOX_MAX_BYTES = 5 * 1024 * 1024
INBOX_REQUIRED_SECTIONS = {"versions", "config", "database"}
# #1977: the inbox is bounded so an enabled support receiver cannot fill the disk: at most 100 bundles and
# 100 MB in total, removing the oldest bundles first and never touching files that are not bundles.
INBOX_MAX_FILES = 100
INBOX_MAX_TOTAL_BYTES = 100 * 1024 * 1024
INBOX_FILE_PREFIX = "pharmacore-diagnostics-"


def diagnostics_bundle_view(request: Request, db: Session, current_user: User) -> Response:
    from datetime import datetime
    origins: list[str] = []
    for m in request.app.user_middleware:  # the origins the running app was configured with
        if m.cls.__name__ == "CORSMiddleware":
            origins = list(m.kwargs.get("allow_origins", []))
    bundle = build_bundle(db, request.app.version, origins)
    log_audit(db, "DIAGNOSTICS_DOWNLOADED", "system", details="diagnostics bundle downloaded", user=current_user)
    db.commit()
    name = f"pharmacore-diagnostics-{clock.now().strftime('%Y%m%d-%H%M%S')}.json"
    return Response(content=json.dumps(bundle, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})



def _inbox_files(inbox_dir: Path) -> list[Path]:
    """The bundles this receiver wrote, oldest first (the timestamped name sorts chronologically)."""
    return sorted((p for p in inbox_dir.glob(f"{INBOX_FILE_PREFIX}*.json") if p.is_file()), key=lambda p: p.name)


def prune_inbox(inbox_dir: Path, keep: str | None = None) -> int:
    """Delete the oldest bundles until the inbox is within INBOX_MAX_FILES and INBOX_MAX_TOTAL_BYTES.

    Only files named like this receiver's bundles are candidates; other files in the directory stay. The
    bundle just accepted (`keep`) and the last remaining bundle are never removed. Returns how many went."""
    files = _inbox_files(inbox_dir)
    total = sum(p.stat().st_size for p in files)
    removed = 0
    i = 0
    while i < len(files) and (len(files) > INBOX_MAX_FILES or total > INBOX_MAX_TOTAL_BYTES):
        p = files[i]
        if p.name == keep or len(files) <= 1:
            i += 1
            continue
        try:
            size = p.stat().st_size
        except FileNotFoundError:
            files.pop(i)
            continue
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        files.pop(i)
        total -= size
        removed += 1
    return removed


async def diagnostics_inbox_receiver(request: Request):
    inbox = (os.getenv("PHARMACORE_DIAGNOSTICS_INBOX_DIR") or "").strip()
    if not inbox:
        return Response(status_code=404)
    body = await request.body()
    from app.core.errors import ApiError
    if len(body) > INBOX_MAX_BYTES:
        raise ApiError(413, "diagnostics_too_large", "Diagnostics bundle is too large.")
    try:
        bundle = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "diagnostics_invalid", "Not a diagnostics bundle.")
    if not isinstance(bundle, dict) or not INBOX_REQUIRED_SECTIONS <= set(bundle.keys()):
        raise ApiError(400, "diagnostics_invalid", "Not a diagnostics bundle.")
    inbox_dir = Path(inbox)
    inbox_dir.mkdir(parents=True, exist_ok=True)
    # #1977: a random suffix keeps two uploads with the same clock instant (frozen clock in tests, a
    # coarse timestamp) from overwriting each other.
    name = f"{INBOX_FILE_PREFIX}{clock.now().strftime('%Y%m%d-%H%M%S-%f')}-{uuid4().hex[:8]}.json"
    (inbox_dir / name).write_bytes(body)
    prune_inbox(inbox_dir, keep=name)
    return {"ok": True, "received": name}

