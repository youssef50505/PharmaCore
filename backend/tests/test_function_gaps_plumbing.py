"""Tests for the plumbing functions nothing exercised (issue #2555).

Login/logout hooks, the client-error report, the rota-overlap SQL, the pg_dump probe and the go-live skip item.
None of them decides money, but each one can fail silently: a hook that never fires, a crash report that leaks the
page route, a constraint query that aliases the wrong columns, or a checklist item that reads PASS because it ran
nothing.
"""
from unittest import mock

from app.core import monitoring
from app.core.db_constraints import ROTA_RANGE_SQL, _aliased, rota_overlap_pairs_sql
from app.modules.auth import session_hooks
from app.modules.platform import backups, go_live


# The three hook lists are process-wide and app/modules/auth/sessions.py registers the real attendance
# handler in them at import. Clearing them for these tests without putting them back left every later
# module in the one-process Main validation run switching users with no handler (#2608), so the file
# saves the registry and restores it.
_SAVED: dict[str, list] = {}


def setup_function(_fn):
    for name in ("switch", "login", "logout"):
        _SAVED[name] = list(getattr(session_hooks, f"_{name}"))
    session_hooks.reset()


def teardown_function(_fn):
    session_hooks.reset()
    for name in ("switch", "login", "logout"):
        getattr(session_hooks, f"_{name}").extend(_SAVED[name])


def test_login_and_logout_hooks_fire_what_was_registered():
    """The quick user switch registers real handlers; the login and logout hooks have to reach them."""
    seen = []
    session_hooks.register_login(lambda db, user, request: seen.append(("login", user)))
    session_hooks.register_logout(lambda db, user, request: seen.append(("logout", user)))
    session_hooks.on_login(None, "youssef", None)
    session_hooks.on_logout(None, "youssef", None)
    assert seen == [("login", "youssef"), ("logout", "youssef")]


def test_with_nothing_registered_the_hooks_are_no_ops():
    """A device with no attendance lane registered still switches users: no handler, no error."""
    session_hooks.on_login(None, "youssef", None)
    session_hooks.on_logout(None, "youssef", None)


def test_reset_clears_every_registered_hook():
    """reset() is what a test or a reload calls; a handler left behind would fire on someone else's login."""
    seen = []
    session_hooks.register_login(lambda db, user, request: seen.append("login"))
    session_hooks.register_logout(lambda db, user, request: seen.append("logout"))
    session_hooks.reset()
    session_hooks.on_login(None, "youssef", None)
    session_hooks.on_logout(None, "youssef", None)
    assert seen == []


def test_is_enabled_reports_the_switch_not_the_dsn():
    """Error reporting is off unless a DSN was configured and initialised: the flag is the answer, not the env."""
    assert isinstance(monitoring.is_enabled(), bool)


def test_capture_client_error_does_nothing_while_reporting_is_off():
    """With reporting off, a page crash is not sent anywhere and does not raise."""
    with mock.patch.object(monitoring, "_enabled", False), \
            mock.patch("sentry_sdk.capture_event") as sent:
        monitoring.capture_client_error(ValueError, [{"filename": "app.js", "lineno": 1}], "/pos?x=1")
    assert not sent.called


def test_capture_client_error_builds_a_scrubbed_event():
    """When it is on: the route loses its query string, non-dict frames are dropped, and the value is redacted."""
    with mock.patch.object(monitoring, "_enabled", True), \
            mock.patch("sentry_sdk.capture_event") as sent:
        monitoring.capture_client_error("TypeError", [{"filename": "a.js"}, "not a frame"],
                                        "/pos?token=secret", level="nonsense")
    event = sent.call_args[0][0]
    assert event["platform"] == "javascript"
    assert event["level"] == "error", "an unknown level falls back to error"
    assert event["contexts"]["page"]["route"] == "/pos"
    assert event["exception"]["values"][0]["stacktrace"]["frames"] == [{"filename": "a.js"}]
    assert event["exception"]["values"][0]["value"] == monitoring.REDACTED


def test_aliased_prefixes_the_rota_columns():
    """The overlap query compares two rows of the same table, so every column has to name its alias."""
    aliased = _aliased("a")
    assert "a.user_id" in aliased and "a.weekday" in aliased
    assert aliased != ROTA_RANGE_SQL


def test_rota_overlap_pairs_sql_compares_two_rows_of_one_person():
    """The integrity scan's overlap finder: same user, a.id < b.id (each pair once), both sides aliased."""
    sql = rota_overlap_pairs_sql()
    assert "FROM rota_entries a JOIN rota_entries b" in sql
    assert "a.user_id = b.user_id AND a.id < b.id" in sql
    assert "a.user_id" in sql and "b.user_id" in sql


def test_pg_tools_available_needs_both_binaries():
    """A backup path that assumes pg_dump exists has to know when it does not."""
    def only(name):
        return "/usr/bin/" + name if name == "pg_dump" else None

    with mock.patch.object(backups.shutil, "which", side_effect=only):
        assert backups.pg_tools_available() is False
    with mock.patch.object(backups.shutil, "which", return_value="/usr/bin/tool"):
        assert backups.pg_tools_available() is True


def test_not_run_marks_a_checklist_item_as_skipped_and_says_how():
    """A go-live check nobody ran is SKIP with the way to run it, never PASS by default."""
    item = go_live.not_run("eta", "ETA sandbox round trip", "Set the sandbox secrets, then run scripts/eta_check.py")
    assert item["status"] == "SKIP"
    assert item["key"] == "eta"
    assert "not run by default" in item["detail"] or "not run by default" in str(item)
