"""Encryption at rest for the snapshots: the key, the encrypt step and the decrypt-on-read copy."""


from app.modules.platform.backups_pg import (  # noqa: F401  (moved out; these names stay importable here)
    _pg_conn,
    pg_tools_available,
    _run_pg,
    _run_pg_restore,
    pg_dump_to,
    pg_restore_from,
    DUMP_SUFFIX
)
"""Database backup helpers, shared by the security router and the scheduled-backup task.

SQLite: the file is copied with the native SQLite Online Backup API, which is consistent
even while the pharmacy is working (WAL-safe).
PostgreSQL: snapshots are pg_dump custom-format files (.dump) and restores use pg_restore
with --clean --if-exists, both against the live DATABASE_URL. pg_dump/pg_restore must be
installed on the server (the Dockerfile already installs them).

Scheduled backup is driven by three settings (editable from PUT /api/settings):
  backup_auto_enabled    "true"/"false" (default "false")
  backup_interval_hours  minimum hours between automatic backups (default 24)
  backup_keep_last       how many automatic+manual snapshots to keep (default 14)
Pre-restore safety copies are never pruned.
"""
import base64
import logging
import hashlib
import os
from pathlib import Path
from typing import Optional



logger = logging.getLogger(__name__)


# Optional encryption at rest: set PHARMACORE_BACKUP_KEY to a passphrase (or a ready-made
# Fernet key) and every new snapshot is stored encrypted; restore, dry-run and download
# decrypt on the fly with the same variable. Without it nothing changes.
_KEY_SALT = b"pharmacore-backup-v1"
ENC_SUFFIX = ".enc"
def _encryption_key() -> Optional[bytes]:
    raw = os.environ.get("PHARMACORE_BACKUP_KEY", "").strip()
    if not raw:
        return None
    from cryptography.fernet import Fernet
    try:
        Fernet(raw.encode())  # a ready-made Fernet key
        return raw.encode()
    except Exception:
        pass
    dk = hashlib.pbkdf2_hmac("sha256", raw.encode(), _KEY_SALT, 200_000, dklen=32)
    return base64.urlsafe_b64encode(dk)
def encrypt_backup(path: Path) -> Path:
    """Encrypt a snapshot in place, returning the .enc path. No-op without a key."""
    key = _encryption_key()
    if key is None:
        return path
    from cryptography.fernet import Fernet
    dest = path.with_name(path.name + ENC_SUFFIX)
    tmp = dest.with_name(dest.name + ".partial")
    try:
        _write_private(tmp, Fernet(key).encrypt(path.read_bytes()))
        os.replace(tmp, dest)  # the .enc either exists complete or not at all
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    path.unlink()  # only after the encrypted copy is safely in place
    return dest
def _write_private(path: Path, data: bytes) -> None:
    """Write data to path readable by the server user only, and flush it to disk."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
def materialize_backup(path: Path) -> tuple[Path, bool]:
    """A readable snapshot path: the file itself, or a decrypted temp copy for .enc files.
    The caller deletes the temp copy when the second element is True. Raises ValueError
    with a clear message when the key is missing or wrong."""
    if not path.name.endswith(ENC_SUFFIX):
        return path, False
    key = _encryption_key()
    if key is None:
        raise ValueError("This backup is encrypted. Set PHARMACORE_BACKUP_KEY to the backup key first.")
    from cryptography.fernet import Fernet, InvalidToken
    inner = path.name[:-len(ENC_SUFFIX)]
    tmp = path.with_name(f".decrypting_{inner}")
    try:
        _write_private(tmp, Fernet(key).decrypt(path.read_bytes()))
    except InvalidToken:
        raise ValueError("This backup cannot be decrypted: the backup key is wrong.")
    return tmp, True
