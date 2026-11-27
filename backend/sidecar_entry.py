"""Production sidecar entrypoint for PharmaCore ERP desktop distribution.

Works identically from a Python source checkout and from a frozen PyInstaller
``onedir`` executable (``pharmacore-engine.exe`` on Windows).

Modes:
  --health-check           Import ``app.main``, verify route registration, print JSON and exit 0.
  --safe-upgrade [--check] Run pre-upgrade backup + Alembic migrations via ``safe_upgrade.main``.
  (default)                Start the embedded Uvicorn HTTP server on ``--host`` / ``--port``.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
from pathlib import Path
from typing import Sequence


def resolve_bundle_root() -> Path:
    """Return the root directory containing ``app``, ``migrations``, and ``alembic.ini``."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def _ensure_import_path() -> Path:
    root = resolve_bundle_root()
    root_str = str(root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    return root


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pharmacore-engine",
        description="PharmaCore ERP embedded backend sidecar",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Interface to bind the HTTP server to (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=18420,
        help="TCP port for the HTTP server (default: 18420)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Uvicorn worker processes for the LAN server PC (default: WEB_CONCURRENCY or 1)",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        help="Uvicorn log level (default: info)",
    )
    parser.add_argument(
        "--health-check",
        action="store_true",
        help="Verify app imports and route registration, print JSON summary, and exit",
    )
    parser.add_argument(
        "--safe-upgrade",
        action="store_true",
        help="Run automatic backup + Alembic migration upgrade and exit",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Used with --safe-upgrade to report migration status without modifying the DB",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(list(argv) if argv is not None else None)


def count_app_routes(app) -> int:
    """Count all registered routes across mounted and included FastAPI routers."""
    def _walk(routes) -> int:
        total = 0
        for route in routes:
            orig_router = getattr(route, "original_router", None)
            if orig_router is not None:
                total += _walk(orig_router.routes)
            elif hasattr(route, "routes") and not hasattr(route, "endpoint"):
                total += _walk(route.routes)
            else:
                total += 1
        return total

    return _walk(app.routes)


def run_health_check(out=print) -> int:
    _ensure_import_path()
    from app.main import app

    routes = count_app_routes(app)
    out(json.dumps({"ok": True, "routes": routes}))
    return 0


def run_safe_upgrade(check_only: bool = False) -> int:
    _ensure_import_path()
    from app.modules.platform import safe_upgrade

    argv = ["--check"] if check_only else []
    return safe_upgrade.main(argv)


def resolve_workers(cli_value: int | None, environ=None) -> int:
    """Worker count: --workers wins, then WEB_CONCURRENCY, else 1. Never below 1."""
    if cli_value is not None:
        return max(1, cli_value)
    raw = (environ if environ is not None else os.environ).get("WEB_CONCURRENCY", "")
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def run_server(host: str, port: int, log_level: str, workers: int = 1) -> int:
    _ensure_import_path()
    import uvicorn

    if workers > 1:
        # Several workers need an import string; each one boots under the
        # PostgreSQL advisory lock so they do not race on a fresh database.
        uvicorn.run(
            "app.main:app",
            host=host,
            port=port,
            log_level=log_level,
            access_log=False,
            workers=workers,
        )
        return 0

    from app.main import app

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level=log_level,
        access_log=False,
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    multiprocessing.freeze_support()
    _configure_stdio()
    args = parse_args(argv)
    if args.health_check:
        return run_health_check()
    if args.safe_upgrade:
        return run_safe_upgrade(check_only=args.check)
    return run_server(
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        workers=resolve_workers(args.workers),
    )


if __name__ == "__main__":
    sys.exit(main())
