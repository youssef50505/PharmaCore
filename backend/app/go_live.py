"""Go-live readiness: read-only checks that answer "is this installation safe to open to real staff?".

Each check returns {key, label, status, detail}. status is PASS, FAIL or SKIP (SKIP = not run here, with the
command that runs it). Nothing is written to the database or the disk. The teammate-area gaps are read from
docs/teammate-handoff.md so the list never goes stale."""
import os
import re
import time
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from .backups import _scheduled_settings, list_backup_files
from .config_checks import WEAK_VALUES, blocking_config_errors, strict_enabled
from .integrity import build_report
from .models import User
from .security import verify_password
from .seed import _demo_enabled

DOCS = Path(__file__).resolve().parent.parent.parent / "docs"
# The owner-side default and the demo passwords that must not exist on a live system.
KNOWN_BAD_PASSWORDS = sorted(WEAK_VALUES | {"admin", "admin1234", "123456"})


def _item(key: str, label: str, status: str, detail: str) -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail}


def check_strict_config(env: dict, is_sqlite: bool) -> dict:
    problems = blocking_config_errors(
        is_sqlite, _demo_enabled(), env.get("PHARMACORE_SECRET_KEY", ""), env.get("PHARMACORE_ADMIN_PASSWORD", ""),
        env.get("PHARMACORE_LOG_LEVEL", ""), True,
    )
    if problems:
        return _item("strict_config", "Production config meets the strict checklist", "FAIL", " | ".join(problems))
    note = "" if strict_enabled(env.get("PHARMACORE_STRICT_CONFIG")) else " (PHARMACORE_STRICT_CONFIG is not switched on yet: set it to 1 to enforce at startup)"
    return _item("strict_config", "Production config meets the strict checklist", "PASS", "secret key, demo off, log level are fine" + note)


def check_demo_off(db: Session) -> dict:
    if _demo_enabled():
        return _item("demo_off", "Demo data is off", "FAIL", "PHARMACORE_DEMO_DATA is on: set it to 0")
    demo_names = {"pharmacist", "cashier", "inventory", "shift", "assistant", "delivery"}
    present = sorted(u.username for u in db.query(User).filter(User.username.in_(demo_names)).all())
    if present:
        return _item("demo_off", "Demo data is off", "FAIL", "demo-style accounts still exist: " + ", ".join(present) + " (check they are real staff or deactivate them)")
    return _item("demo_off", "Demo data is off", "PASS", "flag is off and no demo accounts found")


def check_default_passwords(db: Session) -> dict:
    bad = []
    for u in db.query(User).filter(User.is_active.is_(True)).all():
        for pw in KNOWN_BAD_PASSWORDS:
            try:
                if verify_password(pw, u.password_hash):
                    bad.append(u.username)
                    break
            except Exception:
                break
    if bad:
        return _item("default_passwords", "No active user has a default password", "FAIL", "users still on a known password: " + ", ".join(sorted(bad)))
    return _item("default_passwords", "No active user has a default password", "PASS", "checked against %d known defaults" % len(KNOWN_BAD_PASSWORDS))


def check_backups(db: Session, now: Optional[float] = None) -> dict:
    enabled, interval, _keep = _scheduled_settings(db)
    if not enabled:
        return _item("backups", "Scheduled backups are on and recent", "FAIL", "backup_auto_enabled is off: turn it on in Settings")
    files = list_backup_files()
    if not files:
        return _item("backups", "Scheduled backups are on and recent", "FAIL", "schedule is on but no backup file exists yet")
    age_h = ((now or time.time()) - files[0].stat().st_mtime) / 3600
    limit = max(interval, 1.0) * 2 + 1
    if age_h > limit:
        return _item("backups", "Scheduled backups are on and recent", "FAIL", f"newest backup is {age_h:.1f}h old (interval {interval:g}h): the scheduler may not be running")
    return _item("backups", "Scheduled backups are on and recent", "PASS", f"every {interval:g}h, newest is {age_h:.1f}h old, {len(files)} kept")


def check_integrity(db: Session) -> dict:
    r = build_report(db)
    if r["errors"]:
        return _item("integrity", "Data-integrity scan is clean", "FAIL", f"{r['errors']} error finding(s): run scripts/check_integrity.py")
    extra = f" ({r['warnings']} warning(s))" if r["warnings"] else ""
    return _item("integrity", "Data-integrity scan is clean", "PASS", f"{r['checks_run']} checks, no errors" + extra)


def not_run(key: str, label: str, how: str) -> dict:
    return _item(key, label, "SKIP", "not run by default. " + how)


def open_blockers() -> list[str]:
    """Headings of docs/teammate-handoff.md (entries marked "already done" skipped): gaps in other lanes that the owner should know about."""
    path = DOCS / "teammate-handoff.md"
    if not path.exists():
        return []
    titles = [m.group(1).strip() for m in re.finditer(r"^## (\d+\. .+)$", path.read_text(encoding="utf-8"), re.M)]
    return [t for t in titles if "already done" not in t.lower()]  # fixed items are history, not blockers


def summarize(items: list[dict]) -> dict:
    fails = sum(1 for i in items if i["status"] == "FAIL")
    skips = sum(1 for i in items if i["status"] == "SKIP")
    return {"ok": fails == 0, "failed": fails, "not_run": skips, "passed": len(items) - fails - skips}
