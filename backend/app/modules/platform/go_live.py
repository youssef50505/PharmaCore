"""Go-live readiness: read-only checks that answer "is this installation safe to open to real staff?".

Each check returns {key, label, status, detail}. status is PASS, FAIL or SKIP (SKIP = not run here, with the
command that runs it). Nothing is written to the database or the disk. The teammate-area gaps are read from
docs/teammate-handoff.md so the list never goes stale."""
import re
import time
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.modules.platform.backups import _scheduled_settings, list_backup_files
from app.core.config_checks import WEAK_VALUES, admin_password_problem, blocking_config_errors, secret_key_problem, strict_enabled
from app.modules.platform.integrity import build_report
from app.models import User
from app.core.permissions import OWNER_ROLES
from app.core.security import verify_password
from app.modules.platform.seed import _demo_enabled
from app.shared.print_format import document_count

DOCS = Path(__file__).resolve().parents[4] / "docs"
# The owner-side default and the demo passwords that must not exist on a live system.
KNOWN_BAD_PASSWORDS = sorted(WEAK_VALUES | {"admin", "admin1234", "123456"})


def _uses_known_password(user) -> bool:
    """True when the user's password is one of KNOWN_BAD_PASSWORDS. An unreadable hash counts as not known.

    A boolean predicate, on purpose: reports and logs only ever receive the USERNAME list the
    caller builds with it, never a value produced inside password-checking code."""
    for pw in KNOWN_BAD_PASSWORDS:
        try:
            if verify_password(pw, user.password_hash):
                return True
        except Exception:
            return False
    return False


def _item(key: str, label: str, status: str, detail: str) -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail}


def check_strict_config(env: dict, is_sqlite: bool) -> dict:
    problems = blocking_config_errors(
        is_sqlite, _demo_enabled(), secret_key_problem(env.get("PHARMACORE_SECRET_KEY", "")),
        admin_password_problem(env.get("PHARMACORE_ADMIN_PASSWORD", "")),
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


def check_users_on_known_defaults(db: Session) -> dict:
    """Report item: no active user still signs in with a known default. Returns only usernames
    and status - it is named for what it RETURNS so nothing it returns can be mistaken for
    credential data (the go-live report prints these dicts)."""
    bad = sorted(u.username for u in db.query(User).filter(User.is_active.is_(True)).all() if _uses_known_password(u))
    if bad:
        return _item("default_passwords", "No active user has a default password", "FAIL", "users still on a known password: " + ", ".join(bad))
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


# ---- owner-facing first-day checklist (same data as the go-live script, plus staff and branches) ----

def _step(key, ar, en, ok, detail_ar, detail_en, fix_ar, fix_en, page=None):
    return {"key": key, "label_ar": ar, "label_en": en, "status": "PASS" if ok else "FAIL",
            "detail_ar": detail_ar, "detail_en": detail_en, "fix_ar": "" if ok else fix_ar, "fix_en": "" if ok else fix_en,
            "page": None if ok else page}


def first_day_checklist(db: Session, env: dict) -> dict:
    """Seven things a new owner must do before opening to staff. Read-only. A step is FAIL until done."""
    from app.models import AuditLog, Branch
    from app.modules.platform.backups import list_backup_files

    admins = db.query(User).filter(User.role.in_(OWNER_ROLES), User.is_active.is_(True)).all()
    weak = sorted(u.username for u in admins if _uses_known_password(u))
    key = (env.get("PHARMACORE_SECRET_KEY") or "").strip()
    key_ok = len(key) >= 32 and key.lower() not in WEAK_VALUES
    backups = list_backup_files()
    dry = db.query(AuditLog).filter(AuditLog.action == "BACKUP_DRY_RUN").count()
    branches = db.query(Branch).count()
    staff = db.query(User).filter(User.is_active.is_(True), User.role.notin_(list(OWNER_ROLES))).count()
    from app.modules.finance.ledger import current_opening
    opening = current_opening(db)
    steps = [
        _step("owner_password", "غيّرت كلمة سر المالك", "Owner password changed", not weak,
              "كلمة سر المالك مش من الكلمات المعروفة", "Owner password is not a known default",
              "كلمة سر المالك لسه من الكلمات المعروفة (" + ", ".join(weak) + "). غيّرها من الموظفين.",
              "The owner password is still a known default (" + ", ".join(weak) + "). Change it under Employees.", "employees"),
        _step("secret_key", "مفتاح التشفير متظبط على السيرفر", "Server secret key is set", key_ok,
              "PHARMACORE_SECRET_KEY مظبوط (٣٢ حرف أو أكتر)", "PHARMACORE_SECRET_KEY is set (32+ characters)",
              "اطلب من اللي مشغّل السيرفر يظبط PHARMACORE_SECRET_KEY بقيمة عشوائية طويلة.",
              "Ask whoever runs the server to set PHARMACORE_SECRET_KEY to a long random value."),
        _step("backup_made", "عملت نسخة احتياطية", "A backup has been made", bool(backups),
              f"{document_count(len(backups), 'ar', digits=False, ar_forms=('نسخة', 'نسختان', 'نسخ', 'نسخة'), en_forms=('backup', 'backups'))} محفوظة", f"{len(backups)} backup(s) saved",
              "اضغط «إنشاء نسخة احتياطية الآن» في الصفحة دي.", "Press “Create Backup Snapshot Now” on this page.", "security"),
        _step("restore_tested", "جرّبت إن النسخة بتتفتح (فحص قبل الاسترجاع)", "A backup was checked (restore dry run)", dry > 0,
              "اتعمل فحص لنسخة احتياطية", "A backup dry run was done",
              "من قايمة النسخ اضغط «فحص» على نسخة. ده بيتأكد إنها سليمة من غير ما يغيّر بياناتك.",
              "In the backup list press the check button on a backup. It verifies the file without changing your data.", "security"),
        _step("branches", "الفروع مضافة", "Branches added", branches >= 1,
              f"{document_count(branches, 'ar', digits=False, ar_forms=('فرع', 'فرعان', 'فروع', 'فرع'), en_forms=('branch', 'branches'))}", f"{branches} branch(es)", "ضيف فرع من «إدارة الفروع».", "Add a branch under Branches.", "branches"),
        _step("staff", "الموظفين مضافين بأدوارهم", "Staff created with roles", staff >= 1,
              f"{document_count(staff, 'ar', digits=False, ar_forms=('موظف', 'موظفان', 'موظفين', 'موظف'), en_forms=('staff member', 'staff'))}", f"{staff} active staff", "ضيف الموظفين من «الموظفون والورديات» وادّي كل واحد دوره.",
              "Add your staff under Employees and give each one a role.", "employees"),
        _step("opening_balances", "سجّلت الأرصدة الافتتاحية (الخزنة، المخزون، الموردين، العملاء)", "Opening balances recorded (cash, stock, suppliers, customers)", bool(opening),
              "الأرصدة الافتتاحية مسجلة بتاريخ " + (opening["as_of"].isoformat() if opening else ""),
              "Opening balances are recorded, dated " + (opening["as_of"].isoformat() if opening else ""),
              "سجّل اللي في الخزنة وقيمة المخزون واللي علينا للموردين واللي على العملاء لنا، عشان الدفاتر تبدأ صح.",
              "Enter the cash in the drawer, the stock value, what you owe each supplier and what each customer owes you, so the books start right.", "finance"),
    ]
    done = sum(1 for s in steps if s["status"] == "PASS")
    return {"steps": steps, "done": done, "total": len(steps), "all_done": done == len(steps)}
