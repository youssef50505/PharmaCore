"""GS1 DataMatrix parsing for EPTTS packs (examples taken from the EDA technical FAQ v3)."""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.eptts.gs1 import GS, Gs1Error, expiry_from_yymmdd, expiry_problem, gtin_check_digit_ok, parse  # noqa: E402

# The GTIN printed in the EDA FAQ example (06212345678905) has a wrong check digit; it is illustrative only.
GTIN = "06212345678903"


def test_check_digit():
    assert gtin_check_digit_ok(GTIN)
    assert not gtin_check_digit_ok("06212345678905")  # the FAQ example


def test_parse_human_readable_form():
    c = parse(f"(01){GTIN}(21)A12345XYZ(17)260430(10)BATCH123")
    assert (c.gtin, c.serial, c.batch, c.expiry) == (GTIN, "A12345XYZ", "BATCH123", date(2026, 4, 30))
    assert c.key == f"{GTIN}:A12345XYZ"


def test_parse_raw_with_fnc1_and_symbology_prefix():
    raw = f"]d2{'01'}{GTIN}21A12345XYZ{GS}17260430{'10'}BATCH123"
    assert parse(raw).serial == "A12345XYZ"
    # batch before expiry also works: variable fields end at GS
    raw2 = f"01{GTIN}10BATCH123{GS}17260430{'21'}S1"
    c = parse(raw2)
    assert c.batch == "BATCH123" and c.serial == "S1"


def test_scanner_line_ending_is_ignored():
    assert parse(f"01{GTIN}21S1{GS}17260430{'10'}B\r\n").batch == "B"


def test_expiry_day_zero_is_last_day_of_month():
    assert expiry_from_yymmdd("260600") == date(2026, 6, 30)
    assert expiry_from_yymmdd("280200") == date(2028, 2, 29)


@pytest.mark.parametrize("bad", ["", "   ", f"(01){GTIN}(21)S1(17)260430", f"01{GTIN}21S1{GS}17261340{'10'}B",
                                 "(01)06212345678905(21)S1(17)260430(10)B", f"01{GTIN}99X", "hello"])
def test_bad_scans_raise(bad):
    with pytest.raises(Gs1Error):
        parse(bad)


def test_serial_too_long():
    with pytest.raises(Gs1Error):
        parse(f"(01){GTIN}(21){'A' * 21}(17)260430(10)B")


def test_expired_pack():
    c = parse(f"(01){GTIN}(21)S(17)260430(10)B")
    assert expiry_problem(c, date(2026, 4, 29)) == ""
    # the pack is expired ON its expiry date, matching the catalogue/POS convention
    assert expiry_problem(c, date(2026, 4, 30)) == "pack is expired"
    assert expiry_problem(c, date(2026, 5, 1)) == "pack is expired"
