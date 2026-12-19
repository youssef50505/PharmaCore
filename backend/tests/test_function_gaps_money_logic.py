"""Tests for money and logic functions that nothing exercised (issue #2555).

Each one decides something an owner reads: which account an expense lands on, whether a price move is large,
which advisory lock a key takes, what a VAT book shows for a day with no sales, and which units a cashier may
hand back. None of them had a test of its own; they were only ever reached through a screen or a whole invoice.
"""
import zlib
from decimal import Decimal
from types import SimpleNamespace

from app.modules.analytics.vat_book import TREATMENTS, empty_day
from app.modules.catalog.importing.prices import PriceChange, is_large
from app.modules.finance.ledger import DEFAULT_EXPENSE_ACCOUNT, defaulted_expense_account, expense_account
from app.modules.pos.returns_service import _sold_units
from app.shared.dedupe import lock_key


def test_expense_account_books_a_named_category_on_its_own_account():
    """The chart of accounts: a rent row is 6200, salaries 6100, a written-off debt 6110."""
    assert expense_account("rent") == "6200"
    assert expense_account("salaries") == "6100"
    assert expense_account("bad_debt") == "6110"


def test_expense_account_falls_back_to_miscellaneous():
    """A category the chart does not name is 6900, never a KeyError inside a posting."""
    assert expense_account("something the chart never heard of") == DEFAULT_EXPENSE_ACCOUNT
    assert expense_account(None) == DEFAULT_EXPENSE_ACCOUNT
    assert expense_account("") == DEFAULT_EXPENSE_ACCOUNT


def test_expense_account_normalises_how_a_category_is_typed():
    """The same row typed with a hyphen, a space or capitals books to the same account."""
    assert expense_account("Rent") == "6200"
    assert expense_account(" rent ") == "6200"
    assert expense_account("bad-debt") == "6110"


def test_defaulted_expense_account_says_which_rows_were_guessed():
    """A row booked to 6900 by default is flagged for the owner; a named category is not."""
    assert defaulted_expense_account("rent") is False
    assert defaulted_expense_account("mystery cost") is True
    assert defaulted_expense_account(None) is True


def test_empty_day_is_a_zero_row_for_every_treatment():
    """A VAT book day with no sales shows 0.00 in every treatment column, not a missing column."""
    day = empty_day()
    assert set(day) == set(TREATMENTS)
    assert all(day[t] == Decimal("0") for t in TREATMENTS)


def test_empty_day_hands_out_a_fresh_row_each_time():
    """Each day gets its own dict: filling one day must not prefill the next."""
    first = empty_day()
    first["shop"] = Decimal("99")
    assert empty_day()["shop"] == Decimal("0")


def _change(pct):
    return PriceChange(old_official=Decimal("10"), new_official=Decimal("12"),
                       old_selling=Decimal("10"), new_selling=Decimal("12"), pct=pct, selling_rule="follows")


def test_is_large_reads_the_size_of_the_move_either_way():
    """A price that moved more than the limit is large whether it rose or fell."""
    assert is_large(_change(Decimal("20.0")), 10) is True
    assert is_large(_change(Decimal("-20.0")), 10) is True


def test_is_large_is_false_at_the_limit_and_without_an_old_price():
    """Exactly the limit is not over it, and a first price has no move to measure."""
    assert is_large(_change(Decimal("10.0")), 10) is False
    assert is_large(_change(Decimal("-10.0")), 10) is False
    assert is_large(_change(None), 10) is False


def test_lock_key_is_the_same_integer_for_the_same_key():
    """Every caller already serialised on this int; changing it would let two writers through at once."""
    assert lock_key("sale:42") == lock_key("sale:42")
    assert lock_key("sale:42") == zlib.crc32(b"sale:42") - 2 ** 31


def test_lock_key_separates_different_keys():
    """Two different records must not share one advisory lock."""
    assert lock_key("sale:42") != lock_key("sale:43")
    assert lock_key("a") != lock_key("b")


def test_lock_key_stays_inside_a_signed_32_bit_int():
    """The advisory lock is a Postgres bigint call: the value has to fit a signed 32-bit int."""
    for key in ("", "a", "sale:1", "x" * 200, "عميل:7"):
        assert -2 ** 31 <= lock_key(key) <= 2 ** 31 - 1


def test_sold_units_lists_only_the_units_the_pack_has():
    """A box-only medicine is sold by the box; a boxed-and-stripped one by box, strip or tablet."""
    box_only = SimpleNamespace(strips_per_box=1, tablets_per_strip=1)
    box_and_strip = SimpleNamespace(strips_per_box=3, tablets_per_strip=10)
    box_and_tablet = SimpleNamespace(strips_per_box=1, tablets_per_strip=10)
    assert _sold_units(box_only) == "box"
    assert _sold_units(box_and_strip) == "box or strip or tablet"
    assert _sold_units(box_and_tablet) == "box or tablet"


def test_sold_units_never_names_a_unit_the_pack_cannot_split_into():
    """One strip per box is not a strip-sized pack: naming it would offer a unit the till cannot price."""
    one_strip = SimpleNamespace(strips_per_box=1, tablets_per_strip=5)
    assert "strip" not in _sold_units(one_strip)
