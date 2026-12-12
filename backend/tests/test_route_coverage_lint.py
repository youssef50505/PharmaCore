"""Fail when a route is added and no test ever builds its URL (#1868).

The gate lint (`test_route_gate_lint.py`) guards the door; this one guards the floor under it: a route with no test is a
route whose guard, its money and its refusals have never been run. Without this, the count slides back the week after
someone cleans it up.

The scanning lives in `scripts/route_coverage_census.py` so the number in a report and the number in CI are the same
number. Reading a route's literal template out of the tests does not work - a test writes
``f"/api/advances/{advance['id']}/skip"``, never ``/api/advances/{advance_id}/skip`` - and matching on the first
segment instead of the whole path reads ``/api/einvoice/queue/1/reissue`` as the queue list. Both mistakes were made
while building this; the two tests at the bottom of this file are what stops them coming back.

MERGE ORDER: this file asserts zero unnamed routes, so it goes in after the two tests that get it there
(`test_write_offs_list_1868.py`, `test_einvoice_queue_list_1868.py`).
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND / "scripts"))

import route_coverage_census as census  # noqa: E402


def unnamed_routes():
    """Every (method, path) no test builds a URL for, mount prefixes allowed."""
    built = {literal: census.segments(literal) for literal in census.built_paths(BACKEND)}
    missing = []
    for method, path in census.routes(BACKEND):
        route = census.segments(path)
        if not any(census.matches(route, segments) for segments in built.values()):
            missing.append((method, path))
    return missing


# Routes that exist and that no test builds yet, named one by one. This is debt, not permission: every line is a
# route whose guard, money and refusals have never been run, and every line goes when a test for that route lands
# (the PR adding the test deletes the line in the same commit). Adding a line is an exception that has to be argued
# for in its own comment - why this route is unnamed and when it stops being unnamed - and `test_the_baseline_only
# _holds_routes_that_are_still_unnamed` fails the moment a line here is no longer true, so the list cannot rot.
# The work list for clearing it is issue #2710.
BASELINE = {}
# This list is empty because the debt was paid: on 12 December the census reported `unnamed 0` while these 33 lines
# still claimed work, and two of them carried a verb no route accepts (`GET /api/catalog/vat-treatment/{id}` is a
# PATCH, `GET /api/suppliers/{id}/prices/{id}` is a DELETE). A line here is a route nobody has built a URL for yet;
# it goes in the same PR that adds the test, and `test_the_baseline_only_holds_routes_that_are_still_unnamed` fails
# when a line stops being true, so the list cannot rot the way it did.



def test_every_route_is_built_by_at_least_one_test():
    missing = [r for r in unnamed_routes() if r not in BASELINE]
    assert missing == [], (
        "these routes have no test that builds their URL:\n  "
        + "\n  ".join(f"{method:6} {path}" for method, path in missing)
        + "\n\nAdd a test that calls the route, or delete the route. Do not widen this list: the baseline is debt"
          " with a name, and every line in it is removed by the PR that tests that route."
    )





def test_the_baseline_only_holds_routes_that_are_still_unnamed():
    """The other direction: a line that is no longer true has to go, or the list stops meaning anything."""
    still_unnamed = set(unnamed_routes())
    stale = sorted(set(BASELINE) - still_unnamed)
    assert not stale, f"baseline lines that are no longer unnamed, delete them: {stale}"


def test_the_matcher_reads_an_f_string_and_a_literal_id():
    """A test builds `f"/api/x/{row['id']}/y"`: the placeholder is the test's, the id is a value, and both are one segment."""
    route = census.segments("/api/x/{row_id}/y")
    assert census.matches(route, census.segments("/api/x/{row['id']}/y"))
    assert census.matches(route, census.segments("/api/x/17/y"))


def test_a_shared_prefix_is_not_a_match():
    """`/api/einvoice/queue/1/reissue` is not the queue list: the whole path has to match, not its first segments."""
    queue = census.segments("/api/einvoice/queue")
    assert not census.matches(queue, census.segments("/api/einvoice/queue/1/reissue"))


def test_a_mount_prefix_in_front_still_counts():
    """`/import/runs` is served at `/api/catalog/import/runs`, and the tests build the served path."""
    assert census.matches(census.segments("/import/runs"), census.segments("/api/catalog/import/runs"))
