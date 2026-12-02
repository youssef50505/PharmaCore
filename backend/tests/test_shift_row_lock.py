"""Money in and out of a drawer must serialize against shift close, the way sales do.

close_shift takes the shift row with FOR UPDATE; a caller that reads the open shift WITHOUT the
row lock can key its money to a shift that is closing concurrently (PostgreSQL; the desktop's
WRITE_LOCK already serializes everything). Every money path must therefore pass lock=True.
"""
import ast
import inspect

import app.modules.customers.account_service as account_service
import app.modules.pos.delivery_service as delivery_service
import app.modules.pos.returns_service as returns_service
import app.modules.pos.sales_service as sales_service
import app.modules.pos.shift_lifecycle as shift_lifecycle
from app.core.errors import ApiError


def _unlocked_calls(mod):
    tree = ast.parse(inspect.getsource(mod))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open_shift_for":
            locked = any(kw.arg == "lock" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in node.keywords)
            if not locked:
                bad.append(node.lineno)
    return bad


def test_drawer_money_paths_lock_the_shift_row():
    # sales already locked; returns, debt payments and door remittances must too
    for mod in (sales_service, returns_service, account_service, delivery_service):
        assert _unlocked_calls(mod) == [], f"{mod.__name__} reads the open shift without the row lock"


def test_shift_tagging_reads_stay_unlocked():
    # open_drawer_or_none only tags rows when a drawer happens to be open: a tag is a bonus, never a lock
    assert shift_lifecycle.__dict__["open_drawer_or_none"]  # exists
    assert _unlocked_calls(shift_lifecycle)  # the tagging read is intentionally unlocked


def test_require_open_shift_passes_the_row_lock(monkeypatch):
    seen = {}

    def fake_open(db, branch_id, user, lock=False):
        seen["lock"] = lock
        raise ApiError(409, "shift_required", "Open a shift for this branch before recording a refund or return.")

    monkeypatch.setattr(returns_service, "open_shift_for", fake_open)
    try:
        returns_service.require_open_shift(None, 1, None)
    except ApiError:
        pass
    assert seen.get("lock") is True


def test_debt_payment_locks_shift_before_customer():
    """Lock order is shift -> customer on every money path. record_payment used to take the customer row
    FOR UPDATE first, while a return on that customer holds the shift row and then writes the customer:
    on PostgreSQL the pair deadlocks (reproduced live with two processes against a scratch database).
    The shift lock must come first."""
    src = inspect.getsource(account_service.record_payment)
    shift_pos = src.index("open_shift_for")          # the cash drawer's locked read
    cust_pos = src.index("with_for_update")          # the customer row lock
    assert shift_pos < cust_pos, "record_payment must lock the shift row before the customer row"
