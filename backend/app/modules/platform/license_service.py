"""Runtime side of licensing: reads settings, the license file and the clock, and answers "may this install write?".

Settings (all optional, see docs/licensing.md):
  PHARMACORE_LICENSE_MODE        off (default) | enforce
  PHARMACORE_LICENSE_GRACE_DAYS  days of full function after expiry (default 14)
  PHARMACORE_LICENSE_FILE        license path (default: <data dir>/pharmacore.license)
  PHARMACORE_LICENSE_PUBLIC_KEY  base64url public key; overrides the key compiled in license_public_key.py

Safety rule: licensing never locks anyone out by mistake. With mode=enforce but no public key configured the
state stays "off" and a warning is logged, because a build the owner forgot to key must not freeze a pharmacy.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from app.core import clock
from app.core.database import DATA_DIR
from app.core.envvars import env_int
from app.modules.platform import licensing as L
from app.modules.platform.license_public_key import LICENSE_PUBLIC_KEY

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models import User

logger = logging.getLogger("pharmacore")

_lock = threading.Lock()
_cache: dict = {"key": None, "status": None}
_warned_unkeyed = False


def license_mode() -> str:
    raw = os.getenv("PHARMACORE_LICENSE_MODE", "").strip().lower()
    return L.MODE_ENFORCE if raw == L.MODE_ENFORCE else L.MODE_OFF


def license_path() -> Path:
    return Path(os.getenv("PHARMACORE_LICENSE_FILE") or (DATA_DIR / "pharmacore.license"))


def public_key_text() -> str:
    return (os.getenv("PHARMACORE_LICENSE_PUBLIC_KEY") or LICENSE_PUBLIC_KEY or "").strip()


def _clock_marker() -> Path:
    return license_path().with_name(".license_clock")


def _clock_hint(real, effective) -> str:
    """When the guard holds the date ahead of the PC clock, say so: the owner must not read a plain
    'expired' message and not know that a past wrong clock date is the cause."""
    if effective <= real:
        return ""
    return (f" The app last saw the date {effective.isoformat()} but this PC's clock shows {real.isoformat()}. "
            "If the PC clock was set wrong at some point, set it right and delete the file .license_clock "
            "next to the license file (see docs/licensing.md).")


def get_status(refresh: bool = False) -> L.LicenseStatus:
    """Cheap enough for every write request: the result is cached until the file, the day or a setting changes."""
    global _warned_unkeyed
    machine = L.machine_fingerprint()
    grace = env_int("PHARMACORE_LICENSE_GRACE_DAYS", L.DEFAULT_GRACE_DAYS, minimum=0)
    mode = license_mode()
    pub_text = public_key_text()
    if mode == L.MODE_OFF:
        return L.LicenseStatus(L.STATE_OFF, mode=mode, machine_id=machine, grace_days=grace,
                               message="Licensing is not enforced on this install.")
    if not pub_text:
        if not _warned_unkeyed:
            logger.warning("LICENSE WARNING: PHARMACORE_LICENSE_MODE=enforce but no public key is configured; licensing stays off")
            _warned_unkeyed = True
        return L.LicenseStatus(L.STATE_OFF, mode=mode, machine_id=machine, grace_days=grace,
                               message="Licensing is enabled but this build has no public key, so it is not enforced.")
    path = license_path()
    try:
        st = path.stat()
        file_sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        file_sig = None
    real_today = clock.today()
    today = L.effective_today(real_today, _clock_marker())
    key = (file_sig, today, mode, grace, pub_text, str(path))
    with _lock:
        if not refresh and _cache["key"] == key:
            return _cache["status"]
    try:
        doc = L.read_license_file(path)
        public = L.public_key_from_b64(pub_text)
    except L.LicenseError as exc:
        status = L.LicenseStatus(L.STATE_INVALID, mode=mode, machine_id=machine, grace_days=grace, message=str(exc))
    else:
        status = L.evaluate(doc, public, today, machine, grace)
        hint = _clock_hint(real_today, today) if not status.writable else ""
        status = L.LicenseStatus(**{**status.__dict__, "mode": mode, "message": status.message + hint})
    with _lock:
        _cache["key"], _cache["status"] = key, status
    return status


def install_license(text: str) -> L.LicenseStatus:
    """Validates a license file's text and stores it. Raises LicenseError with a message for the owner.
    A license that would not be usable today (bad signature, other machine, past the grace window) is refused,
    so a mistaken upload can never replace a working license."""
    if license_mode() != L.MODE_ENFORCE or not public_key_text():
        raise L.LicenseError("Licensing is not enabled on this install.")
    doc = L.parse_license_text(text)
    machine = L.machine_fingerprint()
    grace = env_int("PHARMACORE_LICENSE_GRACE_DAYS", L.DEFAULT_GRACE_DAYS, minimum=0)
    real_today = clock.today()
    today = L.effective_today(real_today, _clock_marker())
    candidate = L.evaluate(doc, L.public_key_from_b64(public_key_text()), today, machine, grace)
    if candidate.state not in (L.STATE_VALID, L.STATE_EXPIRING, L.STATE_GRACE):
        raise L.LicenseError((candidate.message or "This license cannot be used on this computer.") + _clock_hint(real_today, today))
    L.write_license_file(license_path(), doc)
    return get_status(refresh=True)


def activate(db: "Session", text: str, user: "User") -> dict:
    """Install a license file the owner uploaded: validate it, leave an audit line, answer with the new status.

    A refused file raises ApiError(422, "license_rejected") carrying the checker's own message."""
    from app.core.errors import ApiError
    from app.core.security import log_audit

    try:
        status = install_license(text)
    except L.LicenseError as exc:
        logging.getLogger("pharmacore").warning("license file refused: %s", exc, exc_info=True)
        raise ApiError(422, "license_rejected",
                       "This license file cannot be used here: bad signature, another computer, expired or damaged.")
    log_audit(db, "LICENSE_ACTIVATED", "system", status.license_id,
              f"license {status.license_id} for {status.customer}, expires {status.expires_at or 'never'}", user=user)
    db.commit()
    return status.as_dict()


def reset_cache() -> None:
    with _lock:
        _cache["key"] = _cache["status"] = None
