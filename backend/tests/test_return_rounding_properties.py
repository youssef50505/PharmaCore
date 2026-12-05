"""Refund allocations conserve every piaster across lines and repeated partial returns."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.modules.pos.returns_service import _plan_sale_refund


def _exercise(total, line_amounts, quantities, groups):
    sale = SimpleNamespace(id=1, total_amount=Decimal(total), items=[
        SimpleNamespace(id=i, quantity=qty, line_total=Decimal(amount), medicine_name_en=f"Item {i}")
        for i, (amount, qty) in enumerate(zip(line_amounts, quantities), 1)
    ])
    returned = {it.id: (0, Decimal("0")) for it in sale.items}
    refunds = []
    db = MagicMock()
    db.query.return_value.filter.return_value.all.side_effect = lambda: [SimpleNamespace(refund_amount=a) for a in refunds]
    with patch("app.modules.pos.returns_service.returned_so_far", side_effect=lambda db, item_id: returned[item_id]):
        for wanted in groups:
            plan = _plan_sale_refund(db, sale, wanted)
            amount = sum((a for *_, a in plan), Decimal("0"))
            refunds.append(amount)
            assert sum(refunds) <= sale.total_amount
            for it, _unit, qty, value in plan:
                assert value >= 0
                done_qty, done_amount = returned[it.id]
                returned[it.id] = (done_qty + qty, done_amount + value)
    assert sum(refunds) == sale.total_amount


def test_many_tiny_lines_cannot_over_refund():
    _exercise("0.03", ["0.01"] * 6, [1] * 6, [{i: 1 for i in range(1, 7)}])


def test_repeated_single_units_cannot_over_refund():
    _exercise("0.02", ["0.04"], [4], [{1: 1}] * 4)


def test_refund_rounding_property_grid():
    for count in range(1, 9):
        for cents in range(1, 13):
            for qty in (1, 2, 4):
                amounts = [str(Decimal(i) / 100) for i in range(1, count + 1)]
                groups = [{i: 1} for i in reversed(range(1, count + 1)) for _ in range(qty)]
                _exercise(str(Decimal(cents) / 100), amounts, [qty] * count, groups)
