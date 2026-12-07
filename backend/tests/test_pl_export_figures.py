"""The P&L export's own figures, per destination (#1712).

The English PDF printed "Gross margin % 33٫3": an Arabic decimal separator on a page whose money cells read 300.00
with a Latin point. The cause was a `.replace(".", "٫")` applied to the percentage with no language guard, while
every other paper figure goes through document_money, which guards it. The spreadsheet was right all along (a real
33.3), so the two destinations are pinned here together: fixing one must not change the other.
"""
import pathlib
import re

from app.modules.analytics.report_extras_service import _pl_formatters

ARABIC_DECIMAL = "\u066b"


def test_english_pdf_money_and_percentage_use_the_latin_point():
    money, pct = _pl_formatters("pdf", "en")
    assert money(300) == "300.00"
    assert pct(33.34) == "33.3"
    assert pct(0) == "0.0"
    assert ARABIC_DECIMAL not in pct(33.34)


def test_arabic_pdf_prints_arabic_digits_and_arabic_separators():
    money, pct = _pl_formatters("pdf", "ar")
    assert money(300) == "٣٠٠٫٠٠"
    assert pct(33.34) == "٣٣٫٣"
    assert pct(0) == "٠٫٠"


def test_the_spreadsheet_keeps_plain_numbers_in_both_languages():
    for lang in ("en", "ar"):
        money, pct = _pl_formatters("xlsx", lang)
        assert money(300) == "300.00", lang  # a cell the owner can sum
        assert pct(33.34) == "33.3", lang


def test_no_call_site_rewrites_the_decimal_separator_itself():
    """The shape of #1712: a separator swap at the call site, with nothing that checks the language first.

    print_format owns the separators (document_money, document_pct). Anywhere else, a bare replace of "." with U+066B
    or "," with U+066C reaches the English paper too."""
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    # both spellings: the character itself and the "\u066b" escape, which is how the line that caused #1712 was
    # written. Matching only the character would have let the original line through.
    dot_swap = re.compile(r"""replace\(\s*['"]\.['"]\s*,\s*['"](?:\u066b|\\u066b)['"]""")
    comma_swap = re.compile(r"""replace\(\s*['"],['"]\s*,\s*['"](?:\u066c|\\u066c)['"]""")
    offenders = []
    for path in sorted(root.rglob("*.py")):
        if path.name == "print_format.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if dot_swap.search(line) or comma_swap.search(line):
                offenders.append(f"{path.relative_to(root)}:{number}: {line.strip()}")
    assert offenders == []
