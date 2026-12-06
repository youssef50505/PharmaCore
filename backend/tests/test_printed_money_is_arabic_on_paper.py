"""Paper is Arabic-Indic, data is data (#1627).

The screen shows ٤٦٠٫٠٠, so the paper has to match it: printed documents carry Arabic-Indic digits with U+066B and
U+066C, and a date a person reads is day/month/year. A spreadsheet is data: an owner has to be able to sum it, so the
xlsx cells stay numeric with the Latin point and its dates stay real date values. The closing export shares one row
builder between the two, so the split has to be pinned here.
"""
from datetime import date, datetime

from app.shared.print_format import (
    document_date,
    document_datetime,
    document_digits,
    document_money,
    document_month,
)

AR = "ar"
EN = "en"


def test_money_carries_arabic_digits_and_arabic_separators():
    assert document_money("1234.5", AR) == "١٬٢٣٤٫٥٠"
    assert document_money(0, AR) == "٠٫٠٠"
    assert document_money("460.00", AR) == "٤٦٠٫٠٠"
    # no Arabic-Indic digit survives into the English form, and the point is the Latin one
    assert document_money("1234.5", EN) == "1,234.50"


def test_dates_read_day_month_year_in_arabic():
    assert document_date(date(2026, 12, 6), AR) == "٠٦/١٢/٢٠٢٦"
    assert document_date(date(2026, 12, 6), EN) == "06/12/2026"  # day/month/year on paper in either language
    assert document_datetime(datetime(2026, 12, 6, 21, 54), AR) == "٠٦/١٢/٢٠٢٦ ٢١:٥٤"
    assert document_month("2026-12", AR) == "١٢/٢٠٢٦"


def test_counts_and_percentages_use_the_paper_digits():
    """A sheet that reads ١٬٥٥٣٫١٥ must not put a Latin 5 in its count column, or a Latin 36.5 in its margin."""
    assert document_digits("5", AR) == "٥"
    assert document_digits("36.5", AR) == "٣٦.٥"
    assert document_digits("5", EN) == "5"


def test_a_figure_cell_prints_larger_and_a_date_does_not():
    """A count is read before the word beside it: ٥ (a circle) and ٠ (a dot) must be different shapes at print size."""
    from app.shared.pdf import _is_figure

    for figure in ("٥", "٠", "١٬٥٥٣٫١٥", "17.8", "-96,973.45", "+5.00", "٣٦٫٥ %"):
        assert _is_figure(figure), figure
    for word in ("٠٦/١٢/٢٠٢٦", "شيفت #1", "PO-2026-0042", "نقدي", ""):
        assert not _is_figure(word), word


def test_the_export_centre_prints_its_period_and_money_for_a_reader():
    """An export's subtitle carried an ISO range and its money columns the Latin point; the xlsx keeps both as built."""
    from app.modules.analytics.report_export import Sheet, paper_rows, period_text

    assert period_text("2026-11-01 إلى 2026-12-06", True) == "٠١/١١/٢٠٢٦ إلى ٠٦/١٢/٢٠٢٦"
    assert period_text("2026-11-01 to 2026-12-06", False) == "01/11/2026 to 06/12/2026"

    sheet = Sheet(["Date", "Total (EGP)", "Margin %"], [["2026-12-06 17:12", "1,519.50", "36.5"]],
                  money_cols=[1], text_cols=[0])
    paper = paper_rows(sheet, True)
    assert paper[0][0] == "٠٦/١٢/٢٠٢٦ ١٧:١٢"
    assert paper[0][1] == "١٬٥١٩٫٥٠"
    assert paper[0][2] == "٣٦٫٥"
    # the spreadsheet keeps the row as built: its money column becomes a number, not Arabic-Indic text
    assert paper_rows(sheet, False)[0][1] == "1,519.50"

def test_hours_and_counts_in_an_export_print_in_the_paper_digits():
    """The attendance sheet printed ٠٫٠٠ beside a Latin 1.35 and a Latin 08:30; every figure column converts."""
    from app.modules.analytics.report_export import Sheet, paper_rows

    sheet = Sheet(["Employee", "Hours", "Late (min)", "Start"], [["د. أحمد حسن", "1.35", "08:30", "09:00 - 17:00"]],
                  text_cols=[0])
    paper = paper_rows(sheet, True)
    assert paper[0][1] == "١٫٣٥"
    assert paper[0][2] == "٠٨:٣٠"
    assert paper[0][3] == "٠٩:٠٠ - ١٧:٠٠", "a shift range is figures too"
    # a cell holding a letter is never a figure: a name, a code and a note print as stored
    assert paper[0][0] == "د. أحمد حسن"
