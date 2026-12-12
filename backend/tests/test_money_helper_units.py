"""Unit tests for the money helpers that decide a bucket edge, a pack and a VAT rate.

These are the small functions the refund, the aging report and the tax line all read, and none of
them was exercised by name before this file: they were only ever reached through a full invoice, so
a wrong edge or a wrong divisor stayed invisible until an owner read the report. Each case here is
the boundary the function is supposed to own, not a round number in the middle.
"""
from decimal import Decimal
from types import SimpleNamespace

from app.modules.customers.account_service import _BUCKET_KEYS, _age_bucket
from app.modules.pos.returns_service import _line_pack, _medicine_tax_rate
from app.modules.pos.shift_read_model import return_cash_part
from app.modules.pos.daily_closing_service import _return_rails as closing_return_rails
from app.shared.values import refund_tax_share_amount


def test_age_bucket_edges():
    """Every receivable bucket edge: the day it opens and the day it closes."""
    assert _age_bucket(-3) == "current"   # an invoice dated in the future is not overdue
    assert _age_bucket(0) == "current"    # sold today
    assert _age_bucket(1) == "1-30"
    assert _age_bucket(30) == "1-30"
    assert _age_bucket(31) == "31-60"
    assert _age_bucket(60) == "31-60"
    assert _age_bucket(61) == "61-90"
    assert _age_bucket(90) == "61-90"
    assert _age_bucket(91) == "90+"
    assert _age_bucket(4000) == "90+"


def test_age_bucket_always_returns_a_known_key():
    """The report indexes its columns by these keys; a bucket outside the set would KeyError the aging page."""
    for days in (-1, 0, 15, 30, 31, 60, 61, 90, 91, 5000):
        assert _age_bucket(days) in _BUCKET_KEYS


def test_line_pack_reads_the_line_not_the_catalogue():
    """The pack a line was sold under: a corrected catalogue must not re-price an old invoice."""
    line = SimpleNamespace(tablets_per_box=30, tablets_per_strip=3)
    assert _line_pack(line) == (30, 3)
    assert _line_pack(SimpleNamespace(tablets_per_box=12, tablets_per_strip=None)) == (12, 0)
    assert _line_pack(SimpleNamespace(tablets_per_box=None, tablets_per_strip=None)) == (0, 0)


def test_line_pack_without_a_line_is_empty_not_an_error():
    """A line that was not recorded (an invoice sold before pack columns) answers (0, 0) and falls back later."""
    assert _line_pack(None) == (0, 0)
    assert _line_pack(SimpleNamespace()) == (0, 0)


def test_medicine_tax_rate_follows_the_medicine_not_the_shop():
    """VAT: the shop rate applies only to a medicine the catalogue treats as taxable."""
    shop = SimpleNamespace(tax_treatment="shop")
    exempt = SimpleNamespace(tax_treatment="exempt")
    zero = SimpleNamespace(tax_treatment="zero")
    unset = SimpleNamespace(tax_treatment=None)
    assert _medicine_tax_rate({"tax_rate": "14"}, shop) == Decimal("0.14")
    assert _medicine_tax_rate({"tax_rate": "0"}, shop) == Decimal("0")
    assert _medicine_tax_rate({"tax_rate": "14"}, exempt) == Decimal("0")
    assert _medicine_tax_rate({"tax_rate": "14"}, zero) == Decimal("0")
    assert _medicine_tax_rate({"tax_rate": "14"}, unset) == Decimal("0.14")


def test_medicine_tax_rate_never_raises_on_a_bad_setting():
    """A settings row that is missing or not a number is a 0% rate, never a 500 inside a refund."""
    shop = SimpleNamespace(tax_treatment="shop")
    assert _medicine_tax_rate({}, shop) == Decimal("0")
    assert _medicine_tax_rate({"tax_rate": None}, shop) == Decimal("0")
    assert _medicine_tax_rate({"tax_rate": "not a number"}, shop) == Decimal("0")


def test_the_tax_inside_a_refund_of_a_zero_total_sale_is_zero():
    """A sale from before the per-line tax columns with a zero total has no tax to pro-rate, and no divide by zero."""
    assert refund_tax_share_amount(Decimal("10.00"), Decimal("5.00"), Decimal("0")) == Decimal("0")
    assert refund_tax_share_amount(Decimal("214.00"), Decimal("14.00"), Decimal("214.00")) == Decimal("14.00")


def test_a_cash_return_hands_back_only_what_is_not_the_insurer_share():
    """The drawer parts with the refund minus the insurer's part and the debt it cancelled - never the whole refund."""
    ret = SimpleNamespace(rails=None, refund_method="cash", refund_amount=Decimal("100.00"),
                          company_part=Decimal("30.00"), debt_part=Decimal("20.00"))
    assert return_cash_part(ret) == Decimal("50.00")


def test_the_day_closing_reads_a_return_net_of_the_insurer_and_the_debt():
    """The closing's return rails carry the same net figure as the drawer: 100 back, 30 insurer, 20 debt = 50 cash."""
    ret = SimpleNamespace(rails=None, refund_method="cash", refund_amount=Decimal("100.00"),
                          company_part=Decimal("30.00"), debt_part=Decimal("20.00"))
    assert closing_return_rails(ret) == {"cash": Decimal("50.00")}
