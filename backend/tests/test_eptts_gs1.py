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


def _in_arabic_indic_digits(text: str) -> str:
    return text.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))


def test_arabic_indic_digits_parse_as_the_same_pack():
    """A pack typed on an Arabic keyboard (HRI with Arabic-Indic digits) IS the same pack: the
    double-sale guard matches GTIN and serial as stored strings, so a second scan in another
    script must not slip past it. The catalogue GS1 parser already normalizes these digits."""
    ascii_scan = f"(01){GTIN}(21)A12345XYZ(17)260430(10)BATCH123"
    arabic_scan = _in_arabic_indic_digits(ascii_scan)
    assert parse(arabic_scan) == parse(ascii_scan)


def test_digits_outside_the_normalized_scripts_are_rejected():
    """Normalization covers Arabic-Indic and Persian; any other Unicode decimal digits (Python's
    isdigit and int() accept them, e.g. Devanagari) must never validate as a GTIN or expiry."""
    devanagari_gtin = "०६२२१००१००००१४"  # 06221001000014 in Devanagari digits, valid check digit
    assert not gtin_check_digit_ok(devanagari_gtin)
    with pytest.raises(Gs1Error):
        expiry_from_yymmdd("२६१२३१")
    with pytest.raises(Gs1Error):
        parse(f"(01){devanagari_gtin}(21)S1(17)260430(10)B")


def test_serial_too_long():
    with pytest.raises(Gs1Error):
        parse(f"(01){GTIN}(21){'A' * 21}(17)260430(10)B")


def test_expired_pack():
    c = parse(f"(01){GTIN}(21)S(17)260430(10)B")
    assert expiry_problem(c, date(2026, 4, 29)) == ""
    # the pack is expired ON its expiry date, matching the catalogue/POS convention
    assert expiry_problem(c, date(2026, 4, 30)) == "pack is expired"
    assert expiry_problem(c, date(2026, 5, 1)) == "pack is expired"
