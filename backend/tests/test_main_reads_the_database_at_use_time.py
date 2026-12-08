"""The app must use the database it is serving, not the one it was imported with.

tests/test_concurrency_races.py points the whole app at its own scratch database: it rebinds
`app.core.database` (engine and SessionLocal) and then sets `.engine` on every module in
`_ENGINE_MODULES`, which includes `app.main`. That covers the engine. It does not cover `SessionLocal`
in the modules that imported it by name, so those kept opening sessions on the shard's database: run
alone, the app seeded and authenticated against a database with no schema and died on
`UndefinedTable: relation branches does not exist`; run after another file it passed, because that
file had created the schema there. The suite's setup, not the test, decided the result.

Both halves are guarded: one test reads the source of the three modules, the other proves the
behaviour by replacing the factory with one that raises and watching each module reach for it.
"""
import inspect
import json
import re

import pytest

from app import main as main_module
from app.core import database as database_state
from app.core import login_throttle, security

MODULES = {
    "app.main": main_module,
    "app.core.security": security,
    "app.core.login_throttle": login_throttle,
}


@pytest.mark.parametrize("name,module", list(MODULES.items()))
def test_the_module_does_not_bind_the_session_factory_by_name(name, module):
    bound = []
    for line in inspect.getsource(module).splitlines():
        if line.startswith("from app.core.database import"):
            bound += [n for n in ("engine", "SessionLocal") if re.search(rf"\b{n}\b", line)]
    assert bound == [], (
        f"{name} binds {bound} at import time, so a rebind of app.core.database never reaches it"
    )


class _FactoryReached(Exception):
    """Raised by the replaced factory: reaching it proves the module asked app.core.database."""


@pytest.fixture()
def factory_that_shouts(monkeypatch):
    def shout():
        raise _FactoryReached

    monkeypatch.setattr(database_state, "SessionLocal", shout)


def test_health_uses_the_factory_in_force(factory_that_shouts):
    body = main_module.health()
    payload = json.loads(body.body) if hasattr(body, "body") else body
    assert payload.get("status") == "degraded", (
        "health() built its session from something other than app.core.database.SessionLocal at call time"
    )


def test_security_uses_the_factory_in_force(factory_that_shouts):
    with pytest.raises(_FactoryReached):
        security.purge_expired_revocations()


def test_login_throttle_uses_the_factory_in_force(factory_that_shouts):
    with pytest.raises(_FactoryReached):
        login_throttle.failed_login_count("probe:reads-the-database-at-use-time")
