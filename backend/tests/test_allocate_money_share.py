"""The invoice-wide amount split never hands a line a negative share.

`allocate_money` spreads a discount (or any whole-invoice amount) over the lines in proportion to their value.
Rounding each earlier line on its own let the earlier shares add up to more than the amount being split, so the
last line absorbed the over-allocation as a negative discount: a 0.06 discount over twelve 1.00 lines gave eleven
lines 0.01 and the twelfth -0.05, and `sales-by-medicine` reported that medicine at 1.05 on a line charged 1.00.
Every figure below is worked out by hand to the piaster.
"""
from decimal import Decimal

from app.shared.values import allocate_money

D = Decimal


def test_a_discount_under_one_piaster_a_line_never_goes_negative():
    # 0.06 over twelve equal lines: the exact share is 0.005 each, so six lines carry 0.01 and six carry 0.00.
    parts = allocate_money(D("0.06"), [D("1.00")] * 12)

    assert sum(parts) == D("0.06")
    assert all(p >= 0 for p in parts), parts
    assert parts.count(D("0.01")) == 6
    assert parts.count(D("0.00")) == 6


def test_no_share_sits_more_than_a_piaster_from_its_exact_share():
    # 0.10 over twenty lines and 0.05 over ten lines are the other two shapes the issue measured.
    for total, lines, cents in ((D("0.10"), 20, 10), (D("0.05"), 10, 5), (D("1.00"), 200, 100)):
        parts = allocate_money(total, [D("1.00")] * lines)

        assert sum(parts) == total, (total, lines)
        assert all(p >= 0 for p in parts), (total, lines, parts)
        assert parts.count(D("0.01")) == cents, (total, lines)
        exact = total / lines
        assert all(abs(p - exact) < D("0.01") for p in parts), (total, lines)


def test_a_discount_that_splits_exactly_is_untouched():
    # 100.00 over three equal lines stays 33.33 / 33.33 / 33.34, and 25.00 stays 8.33 / 8.33 / 8.34.
    assert allocate_money(D("100.00"), [D("1.00")] * 3) == [D("33.33"), D("33.33"), D("33.34")]
    assert allocate_money(D("25.00"), [D("1.00")] * 3) == [D("8.33"), D("8.33"), D("8.34")]
    # Unequal lines: 10.00 over 1 and 2 is a third and two thirds.
    assert allocate_money(D("10.00"), [D("1.00"), D("2.00")]) == [D("3.33"), D("6.67")]


def test_a_negative_amount_is_split_with_the_same_sign():
    # A refund carries the same split as the charge it reverses, with every share negative.
    parts = allocate_money(D("-0.06"), [D("1.00")] * 12)

    assert sum(parts) == D("-0.06")
    assert all(p <= 0 for p in parts), parts
    assert parts.count(D("-0.01")) == 6


def test_an_empty_or_zero_split_stays_zero():
    assert allocate_money(D("0.00"), [D("1.00"), D("2.00")]) == [D("0"), D("0")]
    assert allocate_money(D("5.00"), [D("0"), D("0")]) == [D("0"), D("0")]
