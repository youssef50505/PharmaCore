"""A refund priced from the pack must hand back the VAT that sale line carried, not the shop's rate today.

`refund_gross_for_net` is the one place a till without the invoice turns a net refund into the gross the customer
gets back. Nothing exercised it: a return entered with the invoice reads the paid share instead, so the pack-priced
path had no test of its own until this file.
"""
from decimal import Decimal
from types import SimpleNamespace

from app.shared.values import refund_gross_for_net


def test_a_line_that_carried_vat_returns_its_vat():
    """Net 100.00 on a line that carried 14.00 of VAT: a full 100.00 refund hands back 114.00."""
    line = SimpleNamespace(line_total=Decimal("100.00"), tax_amount=Decimal("14.00"))
    assert refund_gross_for_net(line, Decimal("100.00")) == Decimal("114.00")


def test_a_partial_refund_keeps_the_line_s_own_proportion():
    """Half the net comes back with half the VAT: 50.00 -> 57.00, not the shop rate recomputed."""
    line = SimpleNamespace(line_total=Decimal("100.00"), tax_amount=Decimal("14.00"))
    assert refund_gross_for_net(line, Decimal("50.00")) == Decimal("57.00")


def test_an_exempt_line_returns_no_vat():
    """A medicine with no VAT on its line gets none back: 100.00 in, 100.00 out."""
    line = SimpleNamespace(line_total=Decimal("100.00"), tax_amount=Decimal("0"))
    assert refund_gross_for_net(line, Decimal("100.00")) == Decimal("100.00")


def test_a_line_with_no_net_returns_the_amount_unchanged():
    """A zero or missing line total cannot be a proportion, so the amount the till priced stands as it is."""
    zero = SimpleNamespace(line_total=Decimal("0"), tax_amount=Decimal("0"))
    assert refund_gross_for_net(zero, Decimal("37.50")) == Decimal("37.50")
    assert refund_gross_for_net(SimpleNamespace(), Decimal("37.50")) == Decimal("37.50")


def test_the_vat_comes_from_the_line_not_from_a_rate():
    """Two lines at different effective rates: each returns its own VAT, which a shop-rate read would get wrong."""
    five = SimpleNamespace(line_total=Decimal("100.00"), tax_amount=Decimal("5.00"))
    twenty = SimpleNamespace(line_total=Decimal("100.00"), tax_amount=Decimal("20.00"))
    assert refund_gross_for_net(five, Decimal("100.00")) == Decimal("105.00")
    assert refund_gross_for_net(twenty, Decimal("100.00")) == Decimal("120.00")
