"""The one-time setup code that guards every write of the first-run wizard (#1975).

A fresh deployment starts with no account, so the wizard that creates the first one is reachable by anyone who can
reach the machine. On a pharmacy LAN that is every device in the shop: a stranger who opens the port before the owner
does can create the owner account, or replace the whole database with a snapshot of their own.

The code is generated on this machine, printed to the server console (so whoever installed the server can read it and
nobody who merely browses to it can), required on every write under /api/setup, and deleted the moment setup finishes:
after the first account exists there is nothing left to protect with it, and the routes refuse anyway."""
import hmac
import logging
import os
import secrets
from pathlib import Path
from typing import Optional

from fastapi import Depends, Header
from sqlalchemy.orm import Session

import app.core.database as _dbm
from app.core.database import get_db
from app.core.errors import ApiError
from app.models import User

TOKEN_FILENAME = ".setup_token"
TOKEN_HEADER = "X-Setup-Token"

logger = logging.getLogger(__name__)


def token_path() -> Path:
    return Path(_dbm.DATA_DIR) / TOKEN_FILENAME


class SetupTokenUnreadable(RuntimeError):
    """The setup code file is there but cannot be used. Refusing beats generating a new one in silence: the person
    at the console would be reading a code that is not the live one and would never learn why it is refused."""


def _read_token_file() -> tuple[bool, str]:
    """(the file exists, its content). Unreadable counts as present-but-broken, never as missing."""
    path = token_path()
    try:
        return True, path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False, ""
    except OSError as exc:
        raise SetupTokenUnreadable(
            f"The setup code file {path} exists but could not be read ({exc.__class__.__name__}). "
            "Fix its permissions or delete it and restart the server to print a new code."
        ) from exc


def current_setup_token() -> Optional[str]:
    """The code this machine printed, or None once setup has consumed it."""
    exists, value = _read_token_file()
    if not exists:
        return None
    value = value.strip()
    if not value:
        raise SetupTokenUnreadable(
            f"The setup code file {token_path()} is empty, so no code can be checked. Delete it and restart the "
            "server to print a new one."
        )
    return value


def ensure_setup_token() -> Optional[str]:
    """The code for this machine, created on first use. Never regenerated while the file is there: a server that
    restarts mid-setup must not invalidate the code the owner already wrote down. Once an account exists it is not
    recreated - a fresh code after setup would be a key to a door that is already locked."""
    db = _dbm.SessionLocal()
    try:
        if not setup_is_open(db):
            return current_setup_token()
    finally:
        db.close()
    path = token_path()
    existing = current_setup_token()  # raises when the file is there but broken
    if existing:
        return existing
    path.parent.mkdir(parents=True, exist_ok=True)
    code = secrets.token_urlsafe(24)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # server user only
    except FileExistsError:  # another worker won the race: its code is the one, not ours
        return current_setup_token() or code
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(code)
    return code


def consume_setup_token() -> None:
    """Setup finished: the code is spent. Nothing is left to guard with it, and a leftover file would look live."""
    try:
        token_path().unlink()
    except OSError:
        pass


def setup_is_open(db: Session) -> bool:
    return db.query(User).count() == 0


def require_setup_token(
    x_setup_token: Optional[str] = Header(None, alias=TOKEN_HEADER),
    db: Session = Depends(get_db),
) -> None:
    """Gate for every write under /api/setup (and the backup list, which leaks filenames).

    Answers 409 setup_already_done once an account exists - the same answer the handlers give, but sooner - and 403
    until the code printed on this server's console is presented."""
    if not setup_is_open(db):
        raise ApiError(409, "setup_already_done", "setup_already_done")
    try:
        expected = ensure_setup_token() or ""
    except SetupTokenUnreadable:
        # The sentence is ours and the exception goes to the log only: its text names paths inside this machine, and
        # a screen is not the place for that. The owner has to fix the file, not guess what the server complained about.
        logger.exception("the setup code file exists but could not be read")
        raise ApiError(503, "setup_token_unreadable",
                       "The setup code file exists but cannot be read, so there is no code to compare. Fix its "
                       "permissions or delete it and restart the server to print a new code.",
                       detail_ar=("ملف كود الإعداد موجود بس مش مقروء، فمفيش كود يتقارن. صلّح صلاحياته أو امسحه "
                                  "وشغّل السيرفر تاني عشان يطبع كود جديد."))
    if not x_setup_token or not expected or not hmac.compare_digest(x_setup_token.strip(), expected):
        raise ApiError(
            403, "setup_token_required",
            "This server is waiting for its first setup. Send the setup code printed in the server console "
            f"in the {TOKEN_HEADER} header.",
            detail_ar=("السيرفر لسه مستني الإعداد الأول. ابعت كود الإعداد اللي ظهر في كونسول السيرفر في الهيدر "
                       f"{TOKEN_HEADER}."),
        )


def announce_setup_token(out=None) -> Optional[str]:
    """Print the code when setup is still open, so the owner can read it where the server runs."""
    import logging

    log = logging.getLogger("pharmacore")
    db = None
    try:
        db = _dbm.SessionLocal()
        if not setup_is_open(db):
            return None
    except Exception:  # noqa: BLE001 - never stop the server over this line
        return None
    finally:
        if db is not None:
            db.close()
    existed = token_path().exists()
    try:
        code = ensure_setup_token()
    except SetupTokenUnreadable as exc:
        log.error("first-run setup is open but its code file is unusable: %s", exc)
        return None
    if not code:
        return None
    if existed:
        # Printed once, when it was created. A restart must not spill the code into another log file every time;
        # the person installing it can read the file it lives in.
        line = (f"First-run setup is still open on this server. The setup code is in {token_path()} "
                "(it was printed when it was created).")
        log.warning(line)
        (out or print)(line)
        return None
    line = ("First-run setup is open on this server. Setup code: %s  (needed once, on every setup write; "
            "it is deleted when setup finishes)" % code)
    # The console line is the channel the installer reads. The log line is not: a log shipper carries it off this
    # machine, so only the ends of the code are written there (#1975 review).
    log.warning("First-run setup is open on this server. Setup code: %s...%s (masked; the full code is on the "
                "console line and in %s)", code[:4], code[-4:], token_path())
    (out or print)(line)
    return code
