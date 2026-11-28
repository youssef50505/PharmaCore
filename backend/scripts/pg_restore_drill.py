"""PostgreSQL backup/restore drill: dump the live database, restore it into a FRESH database,
compare the row count of every table, then log in against the restored copy. The source is only read.

Usage (from backend/):
    DATABASE_URL=postgresql://user:pw@host:5432/pharmacore \
    DRILL_LOGIN=admin:the-owner-password \
    python scripts/pg_restore_drill.py [--keep]

The database user needs CREATEDB. The scratch database is named <source>_drill_<timestamp> and is dropped
at the end unless --keep is given. PG_BIN may point at the directory of a pg_dump/pg_restore that is the same
major version as the server. DRILL_LOGIN is optional; without it the login step is skipped.
Exit code 0 only when every table matches and (if given) the login works.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.modules.platform.pg_restore_errors import restore_failure  # noqa: E402


def tool(name: str) -> str:
    return str(Path(os.environ["PG_BIN"]) / name) if os.environ.get("PG_BIN") else name


def libpq(url) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def run(cmd: list[str], timeout: int = 900) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if Path(cmd[0]).name == "pg_restore":
        failure = restore_failure(p.returncode, p.stderr or "")
        if failure:
            raise SystemExit(f"FAIL {failure}")
        return
    if p.returncode != 0:
        tail = (p.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise SystemExit(f"FAIL {Path(cmd[0]).name}: {tail[0]}")


def counts(url) -> dict[str, int]:
    eng = create_engine(url, future=True)
    try:
        with eng.connect() as c:
            names = sorted(inspect(c).get_table_names())
            return {n: c.execute(text(f'SELECT COUNT(*) FROM "{n}"')).scalar() for n in names}
    finally:
        eng.dispose()


def check_login(url, login: str) -> bool:
    user, _, pw = login.partition(":")
    code = (
        "import sys\nfrom fastapi.testclient import TestClient\nfrom app.main import app\n"
        "with TestClient(app) as c:\n"
        f"    r = c.post('/api/auth/login', json={{'username': {user!r}, 'password': {pw!r}}})\n"
        "    ok = r.status_code == 200\n"
        "    if ok:\n"
        "        me = c.get('/api/auth/me', headers={'Authorization': 'Bearer ' + r.json()['access_token']})\n"
        "        ok = me.status_code == 200\n"
        "    sys.exit(0 if ok else 1)\n"
    )
    env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False), PHARMACORE_DEMO_DATA="0")
    env.pop("PHARMACORE_STRICT_CONFIG", None)
    return subprocess.run([sys.executable, "-c", code], cwd=str(BACKEND), env=env, capture_output=True, timeout=120).returncode == 0


def main() -> int:
    keep = "--keep" in sys.argv
    src = make_url(os.environ.get("DATABASE_URL", ""))
    if not src.drivername.startswith("postgresql"):
        print("FAIL DATABASE_URL must be a PostgreSQL URL")
        return 1
    fresh_name = f"{src.database}_drill_{int(time.time())}"
    fresh = src.set(database=fresh_name)
    admin = src.set(database="postgres")
    dump = Path(os.environ.get("TMPDIR", "/tmp")) / f"{fresh_name}.dump"
    t0 = time.time()
    before = counts(src)
    print(f"source: {len(before)} tables, {sum(before.values())} rows")
    run([tool("pg_dump"), "--format=custom", "--file", str(dump), libpq(src)])
    print(f"dump: {dump.stat().st_size // 1024} KB in {time.time() - t0:.1f}s")
    eng = create_engine(admin, future=True, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text(f'CREATE DATABASE "{fresh_name}"'))
    ok = True
    try:
        t1 = time.time()
        run([tool("pg_restore"), "--no-owner", "--no-privileges", "--dbname", libpq(fresh), str(dump)])
        print(f"restore into fresh database {fresh_name}: {time.time() - t1:.1f}s")
        after = counts(fresh)
        for name in sorted(set(before) | set(after)):
            if before.get(name) != after.get(name):
                ok = False
                print(f"MISMATCH {name}: source {before.get(name)} restored {after.get(name)}")
        print("row counts: " + ("all tables match" if ok else "DIFFERENT"))
        login = os.environ.get("DRILL_LOGIN", "")
        if login:
            good = check_login(fresh, login)
            ok = ok and good
            print("login on restored copy: " + ("OK" if good else "FAILED"))
        else:
            print("login on restored copy: skipped (set DRILL_LOGIN=user:password)")
    finally:
        if keep:
            print(f"kept {fresh_name}")
        else:
            with eng.connect() as c:
                c.execute(text(f'DROP DATABASE IF EXISTS "{fresh_name}" WITH (FORCE)'))
        eng.dispose()
        dump.unlink(missing_ok=True)
    print(("PASS" if ok else "FAIL") + f" total {time.time() - t0:.1f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
