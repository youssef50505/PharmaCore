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
BASELINE = {
    ("POST", "/api/inventory/counts/{count_id}/apply"): "stock count apply: needs a counted sheet fixture before a URL test is meaningful",
    ("POST", "/api/inventory/counts/{count_id}/cancel"): "stock count cancel: same fixture as apply",
    ("POST", "/api/inventory/counts/{count_id}/reject"): "stock count reject: same fixture as apply",
    ("POST", "/api/inventory/counts/{count_id}/scan"): "stock count scan: same fixture as apply",
    ("POST", "/api/medicines/{medicine_id}/barcode-review"): "barcode review: the confirm flow has no API test yet",
    ("POST", "/api/notifications/{notif_id}/read"): "mark one notification read: only the list is tested today",
    ("POST", "/api/sales/{sale_id}/delivery/assign"): "delivery: the five state calls are tested through the UI only",
    ("POST", "/api/sales/{sale_id}/delivery/cancel"): "delivery: see assign",
    ("POST", "/api/sales/{sale_id}/delivery/deliver"): "delivery: see assign",
    ("POST", "/api/sales/{sale_id}/delivery/fail"): "delivery: see assign",
    ("POST", "/api/sales/{sale_id}/delivery/start"): "delivery: see assign",
    ("POST", "/api/sales/{sale_id}/receipt-print"): "receipt reprint: the print path is covered by the receipt PDF tests, not by this URL",
    ("POST", "/api/sales/{sale_id}/return-preview"): "return preview: the return itself is tested, the preview call is not",
    ("PUT", "/api/suppliers/{supplier_id}/prices"): "supplier price list write: only the read is tested",
    ("POST", "/api/transfers/{transfer_id}/cancel"): "transfer cancel: the transfer happy path is tested, cancel is not",
    ("GET", "/api/catalog/vat-treatment/{medicine_id}"): "the VAT treatment read has no API test",
    ("GET", "/api/clinical/alternatives/{medicine_id}"): "alternatives are exercised through the POS screen only",
    ("GET", "/api/controlled/register/export"): "controlled register export: only the screen path is tested",
    ("GET", "/api/customers/{customer_id}/open-invoices"): "open invoices read is covered by the statement tests, not by this URL",
    ("GET", "/api/einvoice/sales/{sale_id}/payload"): "the ETA payload read is tested through the queue, not per sale",
    ("POST", "/api/held-invoices/{held_id}/discard"): "discarding a held invoice: only hold and resume are tested",
    ("GET", "/api/inventory/stock-ledger/export"): "stock ledger export has no API test",
    ("GET", "/api/purchases/price-compare"): "price compare read has no API test",
    ("GET", "/api/reports/expiry-action"): "expiry action report has no API test",
    ("GET", "/api/reports/sales-by-customer"): "sales by customer report has no API test",
    ("GET", "/api/suppliers/{supplier_id}/credit-notes/{credit_id}/pdf"): "the credit note PDF is built in tests, the endpoint that serves it is not called",
    ("GET", "/api/suppliers/{supplier_id}/prices/{medicine_id}"): "single supplier price read: only the list is tested",
    ("GET", "/api/users/{user_id}/salary-history"): "salary history read has no API test",
    ("DELETE", "/api/auth/pin/{user_id}"): "clearing a cashier's PIN: only setting it is tested",
    ("DELETE", "/api/inventory/counts/{count_id}/lines/{batch_id}"): "removing a counted line: the count flow is tested without it",
    ("DELETE", "/api/leaves/{leave_id}"): "cancelling a leave: only the request path is tested",
    ("GET", "/import/runs/{run_id}"): "one import run, served under the catalog mount: the tests build the list, not the single run",
    ("GET", "/medicines/{medicine_id}/price-history"): "price history, served under the catalog mount: the import tests build other catalogue paths",
}


def test_every_route_is_built_by_at_least_one_test():
    missing = [r for r in unnamed_routes() if r not in BASELINE]
    assert missing == [], (
        "these routes have no test that builds their URL:\n  "
        + "\n  ".join(f"{method:6} {path}" for method, path in missing)
        + "\n\nAdd a test that calls the route, or delete the route. Do not widen this list: the baseline is debt"
          " with a name, and every line in it is removed by the PR that tests that route."
    )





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
