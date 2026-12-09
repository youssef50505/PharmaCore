"""Tests for the last three entry points in #2555: the page-crash endpoint, the Postgres ALTER and the upgrade CLI.

Each is the outermost edge of something that matters: the endpoint is open to the network before anyone logs in,
the ALTER is how a Postgres install converts a money column, and the CLI is how an owner upgrades a shop's database.
"""
import json
from unittest import mock

from fastapi.testclient import TestClient

import app.main as main_mod
from app.core.migration_helpers import _alter_postgres
from app.modules.platform import safe_upgrade


class _FakeBind:
    def __init__(self):
        self.statements = []

    def execute(self, statement):
        self.statements.append(str(statement))


def test_alter_postgres_converts_to_numeric_with_an_explicit_using():
    """Money columns go to NUMERIC(14,s) with USING, so Postgres converts the existing values instead of refusing."""
    bind = _FakeBind()
    _alter_postgres(bind, "sales", [("total_amount", 2)], to_numeric=True)
    sql = bind.statements[0]
    assert 'ALTER TABLE "sales"' in sql
    assert 'ALTER COLUMN "total_amount" TYPE NUMERIC(14,2) USING "total_amount"::numeric(14,2)' in sql


def test_alter_postgres_converts_back_to_double_precision():
    """The reverse direction is the same one statement, with its own USING clause."""
    bind = _FakeBind()
    _alter_postgres(bind, "sales", [("total_amount", 2)], to_numeric=False)
    assert "DOUBLE PRECISION USING" in bind.statements[0]


def test_upgrade_cli_passes_check_only_when_asked():
    """`--check` is a dry run: the CLI must hand that flag to the runner instead of upgrading."""
    with mock.patch.object(safe_upgrade, "run", return_value=0) as runner:
        assert safe_upgrade.main(["--check"]) == 0
    runner.assert_called_once_with(check_only=True)


def test_upgrade_cli_upgrades_when_no_flag_is_given():
    with mock.patch.object(safe_upgrade, "run", return_value=0) as runner:
        assert safe_upgrade.main([]) == 0
    runner.assert_called_once_with(check_only=False)


def _client():
    return TestClient(main_mod.app)


def test_client_event_answers_204_without_looking_while_reporting_is_off():
    """The page can crash before login; with reporting off the endpoint takes the payload and drops it."""
    main_mod._client_reports.clear()
    with mock.patch.object(main_mod, "error_reporting_on", return_value=False):
        r = _client().post("/api/monitoring/client-event", json={"type": "TypeError", "route": "/pos"})
    assert r.status_code == 204


def test_client_event_forwards_a_scrubbed_report_when_reporting_is_on():
    main_mod._client_reports.clear()
    with mock.patch.object(main_mod, "error_reporting_on", return_value=True), \
            mock.patch.object(main_mod, "capture_client_error") as capture:
        r = _client().post("/api/monitoring/client-event",
                           json={"type": "TypeError", "route": "/pos", "frames": [{"filename": "a.js"}]})
    assert r.status_code == 204
    assert capture.called


def test_client_event_refuses_an_oversized_body():
    """The endpoint is open to the network: a body past the cap is refused, not parsed."""
    main_mod._client_reports.clear()
    with mock.patch.object(main_mod, "error_reporting_on", return_value=True):
        big = json.dumps({"type": "TypeError", "pad": "x" * (main_mod.CLIENT_REPORT_MAX_BYTES + 1)})
        r = _client().post("/api/monitoring/client-event", content=big,
                           headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_client_event_rate_limits_after_the_window_is_full():
    """A crashing page in a loop cannot flood the report: past the limit the answer is 429 with a retry hint."""
    main_mod._client_reports.clear()
    with mock.patch.object(main_mod, "error_reporting_on", return_value=True), \
            mock.patch.object(main_mod, "capture_client_error"):
        for _ in range(main_mod.CLIENT_REPORT_LIMIT):
            assert _client().post("/api/monitoring/client-event", json={"type": "TypeError"}).status_code == 204
        r = _client().post("/api/monitoring/client-event", json={"type": "TypeError"})
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    main_mod._client_reports.clear()
