"""A test module that clears the process-wide hook registry has to put it back (#2608).

`tests/test_function_gaps_plumbing.py` calls `session_hooks.reset()` before every test. The three hook
lists are process-wide, and `app/modules/auth/sessions.py` registers the real attendance switch handler
into `_switch` at import time. `reset()` wipes it, and in the one-process run Main validation uses, every
later module switches users with no handler: `POST /api/auth/switch` answers 200 but no work session is
closed or opened, and the old token keeps working. Pull-request CI stayed green because it runs the suite
in shards, where those files land in different processes.
"""
from app.modules.auth import session_hooks
from app.modules.auth import sessions
from tests import test_function_gaps_plumbing as plumbing


def _registry() -> dict:
    return {name: list(getattr(session_hooks, f"_{name}")) for name in ("switch", "login", "logout")}


def test_the_hook_clearing_module_leaves_the_registry_as_it_found_it():
    assert sessions._hook_switch in session_hooks._switch, "sessions.py registers its switch handler at import"
    before = _registry()
    try:
        plumbing.setup_function(None)
        teardown = getattr(plumbing, "teardown_function", None)
        assert teardown is not None, "the module clears the process-wide hook registry and never restores it"
        teardown(None)
        assert _registry() == before
        assert sessions._hook_switch in session_hooks._switch
    finally:
        # leave the registry as this test found it, even when the assertion above fails
        session_hooks.reset()
        for name in ("switch", "login", "logout"):
            getattr(session_hooks, f"_{name}").extend(before[name])
