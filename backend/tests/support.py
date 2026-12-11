"""Small helpers shared by the API tests (login and authorized calls).

Each test file still builds its own isolated database, because the database file is chosen
at import time. Only the repeated login boilerplate lives here.

A test database is never empty: `seed_database` fills it with a demo shop whose suppliers,
customers, stock and ledger already carry numbers. So assert what a change is worth, not the total
it lands on - the delta of the row, the account or the report the change touches - and check that
your row is in the answer rather than that it is the only row. Three reds on #2541 came from
breaking this rule inside the tests, not from the product, and each one cost a CI run.
"""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Mapping

from fastapi.testclient import TestClient

from app.core.json_money import dump_exact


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


def move_calendar(day) -> None:
    """Move the suite's frozen business clock to `day`, for every module at once.

    The suite freezes the clock in conftest, and modules that bind it at import time keep that
    binding: patching app.core.clock alone leaves the ledger on the original date while the sale
    takes the new one (a November invoice posting into December, and a test that fails on 0.00
    instead of 28.00 with nothing to show why). The anchor conftest reads on every call is the one
    lever that moves both, so a test that needs another month calls this and nothing else.
    """
    from app.core import clock

    suite_globals = clock.now.__globals__
    anchor = suite_globals.get("_CLOCK_ANCHOR")
    if anchor is None:  # a direct unittest run, with no conftest: pin the clock module itself
        _pin_clock_module(clock, day)
        return
    suite_globals["_CLOCK_ANCHOR"] = anchor.replace(year=day.year, month=day.month, day=day.day)


def _pin_clock_module(clock, day) -> None:
    """Pin a clock module to `day`, for a run with no conftest anchor to move (a direct unittest run).

    `today()` has to stay a reader of `now()` at call time, exactly as `app/core/clock.py` defines it:
    every test that dates a write with `mock.patch("app.core.clock.now", ...)` moves the day through
    `now()`, and a `today = lambda: day` constant made those patches silently do nothing (#2144)."""
    clock.now = lambda: datetime(day.year, day.month, day.day, 11, 0, 0)  # noqa: E731
    clock.today = lambda: clock.now().date()  # noqa: E731


def app_now() -> datetime:
    """The clock the database uses: naive wall-clock time in the pharmacy's timezone.

    Bound any assertion about a seeded or app-created timestamp with this, never with datetime.now(): CI runs in
    UTC, the app writes Cairo wall time, and the host clock then makes correct rows look like they came from the
    future (see docs/TESTING.md)."""
    from app.core import clock

    return clock.now()

# The shop's standard rate, for the tests that only need a bill to exist (Law 149 of 2026, art. 3: 14% from
# FY2017/18). A test that measures tax, a total or a fee keeps its own figures written out: the helper is for tests
# whose subject is something else, so that a rate change is one edit here instead of sixty edits there.
SHOP_VAT_PCT = "14"


def tender(net, pct: str = SHOP_VAT_PCT) -> Decimal:
    """What the customer hands over for a net basket, in the server's own arithmetic.

    The server rounds the tax to the piaster on the net and then adds it (`sales_service`), so a test that tenders
    the net price is one shop rate away from `payment_insufficient`. Use it for a test whose subject is not the tax:

        amount_paid=float(tender(total))

    and keep the literal numbers in a test that asserts what the tax is.
    """
    net = Decimal(str(net)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    tax = (net * Decimal(str(pct)) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return net + tax


def assert_money_delta(case, before, after, change, what="the figure"):
    """Assert a money figure moved by exactly the change the test is worth.

    Three red runs in one night came from asserting absolute numbers instead of deltas (#2082): a test expected the
    seeded shop's aging bucket to read 200.00, another compared the whole book's aging total with account 2000, and a
    third expected a supplier's balance to be 6,836.00. None of those is a fact about the code; each is a fact about the
    fixture, and the fixture moves whenever the demo changes. Read the figure before, read it after, assert the
    difference. If a test genuinely needs a shop-wide total, compare it with the record that should equal it, not with
    a number typed into the test.
    """
    got = Decimal(str(after or 0)) - Decimal(str(before or 0))
    case.assertEqual(got, Decimal(str(change)), f"{what} moved by {got}, expected {change}")


class ExactTestClient(TestClient):
    """A test client whose `json=` bodies carry a Decimal as a JSON number with its exact digits.

    Money columns are read as Decimal (#2543), so a test that reads a figure from the database and posts it back
    holds a Decimal, and the client's own `json.dumps` refuses it. Sending `str(amount)` instead would turn the field
    into a JSON string and stop testing the numeric path a real client uses. This renders the body as JSON text with
    the Decimal's own digits, so the request still carries a number, exactly the one the test meant.
    """

    def request(self, method, url, *, json=None, content=None, headers=None, **kwargs):
        if json is not None:
            content = dump_exact(json)
            headers = dict(headers or {})
            headers.setdefault("Content-Type", "application/json")
        return super().request(method, url, content=content, headers=headers, **kwargs)


def dec(value):
    """The same number as a `Decimal`.

    Money columns read as `Decimal` now (#2543), so an expectation written as a float literal compares a binary
    double against exact digits and fails on a figure that never moved: `Decimal('3869.08') != 3869.08`. Passing both
    sides through here keeps the hand-written number and compares its digits.
    """
    if isinstance(value, (Decimal, bool)) or not isinstance(value, (int, float)):
        return value
    return Decimal(str(value))


def dec_map(values):
    """`dec` over a dict's values, for a whole row compared at once."""
    return {k: dec(v) for k, v in values.items()}
