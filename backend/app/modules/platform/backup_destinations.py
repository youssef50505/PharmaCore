"""Optional second destination for backups (the "offsite copy").

The primary backup directory sits on the same machine as the database, so a dead, stolen or
burnt PC loses both at once. When the owner sets ``backup_second_dir`` (Settings), every new
snapshot is mirrored to that folder: an external drive, or a network path to a second shop PC
over the LAN. Empty setting = off, exactly one extra copy, no paid cloud and no new accounts.

The destination is pluggable on purpose: anything implementing ``put``/``list``/``prune`` can
slot in later (cloud storage) without touching the backup flow.

Mirroring NEVER fails the backup itself: a missing, unwritable or full destination is logged
as a warning and the local snapshot still counts. A restore only ever needs one good copy.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Optional

logger = logging.getLogger("pharmacore.backups")


class LocalDirDestination:
    """A second copy of every snapshot in another local or LAN-mounted folder."""

    def __init__(self, directory: Path, prefix: str):
        self.directory = directory
        self.prefix = prefix

    def put(self, src: Path) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        dest = self.directory / src.name
        shutil.copy2(src, dest)
        return dest

    def list(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        files = [p for p in self.directory.glob(f"{self.prefix}*") if p.is_file() and not p.name.startswith(".")]
        return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)

    def prune(self, keep_last: int) -> list[str]:
        deleted = []
        for p in self.list()[max(keep_last, 0):]:
            try:
                p.unlink()
                deleted.append(p.name)
            except OSError:
                pass
        return deleted


def second_destination(raw_dir: str, prefix: str, primary_dir: Path) -> Optional[LocalDirDestination]:
    """Build the second destination from the setting, or None when off or misconfigured.

    Misconfigured means: not an absolute path, or the same folder as the primary backup
    directory (a "second copy" next to the first protects against nothing).
    """
    raw_dir = (raw_dir or "").strip()
    if not raw_dir:
        return None
    directory = Path(raw_dir)
    if not directory.is_absolute():
        logger.warning("backup_second_dir %r is not an absolute path; second copy skipped", raw_dir)
        return None
    try:
        if directory.resolve() == primary_dir.resolve():
            logger.warning("backup_second_dir points at the primary backup folder; second copy skipped")
            return None
    except OSError:
        pass
    return LocalDirDestination(directory, prefix)


def mirror_snapshot(src: Path, dest: Optional[LocalDirDestination], keep_last: int) -> Optional[str]:
    """Copy one snapshot to the second destination and prune it there.

    Returns a short status for the caller's log line, or raises nothing: every failure is
    caught, logged and turned into a status string so the backup flow never breaks on a
    sleeping LAN PC or an unplugged drive.
    """
    if dest is None:
        return None
    try:
        copied = dest.put(src)
        deleted = dest.prune(keep_last)
        status = f"second copy at {copied}"
        if deleted:
            status += f"; pruned there: {', '.join(deleted)}"
        logger.info("Backup mirrored: %s -> %s", src.name, copied)
        return status
    except OSError as exc:
        logger.warning("Backup second copy failed (local snapshot is fine): %s", exc)
        return f"second copy FAILED: {exc}"
