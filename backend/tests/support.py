"""Small helpers shared by the API tests (login and authorized calls).

Each test file still builds its own isolated database, because the database file is chosen
at import time. Only the repeated login boilerplate lives here.
"""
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
