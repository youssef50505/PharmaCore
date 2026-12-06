"""Small helpers shared by the API tests (login and authorized calls).

Each test file still builds its own isolated database, because the database file is chosen
at import time. Only the repeated login boilerplate lives here.
"""
from datetime import datetime
from typing import Dict, Mapping


def login_headers(client, accounts: Mapping[str, tuple]) -> Dict[str, Dict[str, str]]:
    """Log in every (username, password) pair and return {key: {"Authorization": "Bearer ..."}}.

    Fails loudly with the server's answer when a login is refused, instead of a KeyError later.
    """
    headers = {}
    for key, (username, password) in accounts.items():
        r = client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, f"login of {username} failed: {r.status_code} {r.text}"
        headers[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return headers


def run_closing_migration(engine) -> None:
    """Run the 'close manual ALTERs' Alembic revision against `engine` and nothing else.

    Replaces the start-up ALTERs the app used to run. Tests that build an old-schema database call this,
    exactly like `python -m app.safe_upgrade` would, instead of importing a function from app.main.
    """
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = next((Path(__file__).resolve().parent.parent / "migrations" / "versions").glob("*_close_manual_alters.py"))
    spec = importlib.util.spec_from_file_location("close_manual_alters_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn, opts={"render_as_batch": engine.dialect.name == "sqlite"})):
            module.upgrade()


def app_now() -> datetime:
    """The clock the database uses: naive wall-clock time in the pharmacy's timezone.

    Bound any assertion about a seeded or app-created timestamp with this, never with datetime.now(): CI runs in
    UTC, the app writes Cairo wall time, and the host clock then makes correct rows look like they came from the
    future (see docs/TESTING.md)."""
    from app.core import clock

    return clock.now()


def header_row_index(rows, value=None) -> int:
    """The 0-based index of the header row in a sheet read as a list of rows.

    An XLSX export carries a title block (what the report is, its period, the branch) above the header row, so a
    test must not assume row 1 is the header. With `value`, the header is the first row holding that exact cell
    value; without it, the header is the first row whose every used cell is filled, which the title block never
    is because it fills only column A.
    """
    for i, row in enumerate(rows):
        cells = list(row)
        if value is not None:
            if value in cells:
                return i
        elif len(cells) > 1 and all(c not in (None, "") for c in cells):
            return i
    wanted = f"the cell {value!r}" if value is not None else "a fully filled row"
    raise AssertionError(f"no header row: no row holds {wanted}; the sheet starts {[list(r) for r in rows[:4]]}")
