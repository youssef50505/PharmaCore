"""Dump the application's own route table as JSON, so two commits can be compared.

The table `app.routes` is the authority on what the API serves: a decorator in a file says what the author meant, the
table says what FastAPI mounted, mount prefixes included. Reading routes out of the source with a regex is how a
route gets "counted" that the app never serves (see docs/route-inventory.md).

Usage, one worktree per commit:

    git worktree add /tmp/before <commit>
    python3 backend/scripts/route_table.py --root /tmp/before > /tmp/before.json
    python3 backend/scripts/route_table.py --root . > /tmp/after.json

Then compare `(method, path)` pairs. Import only: no database is touched, and DATABASE_URL defaults to a throwaway
SQLite file so the import cannot reach a real one.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path


def dump(root: Path) -> list[dict]:
    sys.path.insert(0, str(root / "backend"))
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mkdtemp(prefix="route_table_") + "/routes.db")
    from app.main import app  # imported here: the path has to be set first

    rows = []
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None) or set()
        if not path:
            continue
        endpoint = getattr(route, "endpoint", None)
        fn = f"{getattr(endpoint, '__module__', '')}.{getattr(endpoint, '__name__', '')}"
        for method in sorted(methods):
            if method in ("HEAD", "OPTIONS"):
                continue
            rows.append({"method": method, "path": path, "fn": fn})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="checkout to read (default: the current one)")
    args = parser.parse_args()
    rows = dump(Path(args.root).resolve())
    json.dump(rows, sys.stdout, ensure_ascii=False)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
