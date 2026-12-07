"""A count and the noun it counts agree in Arabic (#1716).

The totals row of the Arabic sales sheet read "3 فاتورة" and the purchases sheet "3 أمر": the number took its Latin
digit and the noun stayed singular whatever the count. Arabic agrees the noun with the number in four ranges (one
singular, two dual, three to ten plural, eleven and up singular again), so the form belongs to one helper rather than
to each call site - the two filed lines were two of a larger family.
"""
import pathlib

from app.shared.print_format import document_count

INVOICE = ("فاتورة", "فاتورتان", "فواتير", "فاتورة")
INVOICE_EN = ("invoice", "invoices")


def test_arabic_takes_all_four_forms():
    assert document_count(1, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١ فاتورة"
    assert document_count(2, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "فاتورتان"
    assert document_count(3, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "٣ فواتير"
    assert document_count(10, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١٠ فواتير"
    assert document_count(11, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١١ فاتورة"
    assert document_count(99, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "٩٩ فاتورة"


def test_only_the_last_two_digits_decide_above_a_hundred():
    """مائة فاتورة, and 103 فواتير - the hundreds do not change the noun's form."""
    assert document_count(100, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١٠٠ فاتورة"
    assert document_count(103, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١٠٣ فواتير"
    assert document_count(1000, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "١٠٠٠ فاتورة"


def test_the_numeral_follows_the_sheet():
    """Decided 2026-12-07: Arabic-Indic on the Arabic sheet, Latin on the English one, so a counted row does not mix
    two digit systems beside money cells that are already Arabic-Indic. This moves a pinned expectation in
    test_report_exports on purpose, it does not correct a test that was wrong."""
    assert document_count(3, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "٣ فواتير"
    assert document_count(3, "en", ar_forms=INVOICE, en_forms=INVOICE_EN) == "3 invoices"
    for lang, expected in (("ar", "١٢"), ("en", "12")):
        assert document_count(12, lang, ar_forms=INVOICE, en_forms=INVOICE_EN).startswith(expected + " ")


def test_english_keeps_its_own_two_forms_and_latin_digits():
    assert document_count(1, "en", ar_forms=INVOICE, en_forms=INVOICE_EN) == "1 invoice"
    assert document_count(2, "en", ar_forms=INVOICE, en_forms=INVOICE_EN) == "2 invoices"
    assert document_count(11, "en", ar_forms=INVOICE, en_forms=INVOICE_EN) == "11 invoices"


def test_zero_counts_as_the_many_form_not_a_dual():
    assert document_count(0, "ar", ar_forms=INVOICE, en_forms=INVOICE_EN) == "٠ فاتورة"


def test_no_sheet_builds_a_counted_row_by_hand():
    """The shape of #1716: `f"{count} " + pick(..., "فاتورة")`. A counted row goes through count_label."""
    backend = pathlib.Path(__file__).resolve().parents[1]
    source = (backend / "app/modules/analytics/report_export.py").read_text(encoding="utf-8")
    assert 'f"{count} " + req.pick' not in source
    assert 'f"{count} ' not in source
