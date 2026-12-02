"""Read-only go-live readiness report: one PASS / FAIL / SKIP line per item. Changes nothing.

Usage (from backend/, with the same environment as the server, including DATABASE_URL):
    python scripts/go_live_check.py [--run-verify] [--run-drill] [--json]

--run-verify  also runs scripts/verify.sh (dev gates, takes minutes; only meaningful on a checkout with node)
--run-drill   also runs scripts/pg_restore_drill.py (PostgreSQL only; needs CREATEDB, sets up and drops a scratch DB)
Exit code 1 when any item FAILs. SKIP means not run here. Open teammate-area gaps are printed but do not change the exit code.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.modules.platform import go_live as gl  # noqa: E402
from app.core.database import IS_SQLITE, SessionLocal  # noqa: E402


def run_cmd(key: str, label: str, cmd: list[str], cwd: Path) -> dict:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return gl._item(key, label, "FAIL", f"could not run: {exc}")
    tail = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-1:] or [""]
    return gl._item(key, label, "PASS" if p.returncode == 0 else "FAIL", tail[0])


def main() -> int:
    args = set(sys.argv[1:])
    env = dict(os.environ)
    db = SessionLocal()
    try:
        items = [
            gl.check_strict_config(env, IS_SQLITE),
            gl.check_demo_off(db),
            gl.check_users_on_known_defaults(db),
            gl.check_backups(db),
            gl.check_integrity(db),
        ]
    finally:
        db.close()
    if "--run-drill" in args and not IS_SQLITE:
        items.append(run_cmd("restore_drill", "Backup restores into a fresh database", [sys.executable, "scripts/pg_restore_drill.py"], BACKEND))
    elif IS_SQLITE:
        items.append(gl.not_run("restore_drill", "Backup restores into a fresh database", "PostgreSQL only; on SQLite restore a backup from Settings > Backups on a copy."))
    else:
        items.append(gl.not_run("restore_drill", "Backup restores into a fresh database", "run: python scripts/pg_restore_drill.py (or add --run-drill)"))
    if "--run-verify" in args:
        items.append(run_cmd("verify", "verify.sh merge gates", ["bash", "scripts/verify.sh"], BACKEND.parent))
    else:
        items.append(gl.not_run("verify", "verify.sh merge gates", "run: ./scripts/verify.sh (or add --run-verify)"))
    blockers = gl.open_blockers()
    summary = gl.summarize(items)
    if "--json" in args:
        print(json.dumps({"items": items, "summary": summary, "open_blockers": blockers}, ensure_ascii=False, indent=2))
    else:
        for i in items:
            print(f"{i['status']:4}  {i['label']}\n      {i['detail']}")
        print(f"\n{summary['passed']} passed, {summary['failed']} failed, {summary['not_run']} not run")
        print(f"\nOpen blockers in other lanes (docs/teammate-handoff.md): {len(blockers)}")
        for b in blockers:
            print("  -", b)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
