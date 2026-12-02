"""Customer-row lock pins (area 2, after area 4's #827 race-harness pass).

debt_balance and loyalty_points are written as ABSOLUTE values computed from the row's
current state in create_sale, create_return, refund_sale, delivery shortfall, delivery
remit and record_payment. record_payment locks the row FOR UPDATE; if any of the writers
above reads the row unlocked - or serves a stale copy from the session identity map -
a concurrent payment's update is silently lost (lost-update class, PostgreSQL; the desktop
single-process WRITE_LOCK already serializes it there). Every read feeding an absolute
write must be FOR UPDATE + populate_existing, mirroring the batch-lock pattern in returns.
"""
import inspect
import re

from app.modules.customers import account_service
from app.modules.pos import delivery_service, returns_service, sales_service


def _unlocked_customer_reads(src: str) -> list:
    bad = []
    for m in re.finditer(r"db\.query\(Customer\)[^\n]*|db\.get\(Customer[^\n]*", src):
        line = m.group(0)
        if "with_for_update" not in line or "populate_existing" not in line:
            bad.append(line.strip()[:100])
    return bad


def test_sales_service_customer_reads_are_locked():
    assert _unlocked_customer_reads(inspect.getsource(sales_service)) == []


def test_returns_service_customer_reads_are_locked():
    assert _unlocked_customer_reads(inspect.getsource(returns_service)) == []


def test_delivery_service_customer_reads_are_locked():
    assert _unlocked_customer_reads(inspect.getsource(delivery_service)) == []


def test_record_payment_lock_refreshes_the_row():
    # the idempotency probe earlier in record_payment can leave a stale Customer in the
    # identity map; without populate_existing the locked read returns that stale copy
    src = inspect.getsource(account_service.record_payment)
    lock = src.index("with_for_update")
    assert "populate_existing" in src[lock:lock + 200]
