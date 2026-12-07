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


def test_a_margin_prints_the_separator_of_its_own_language():
    """#1712: the English P&L printed "33٫3" - an Arabic decimal separator on a page whose money reads 300.00.

    A percentage is a figure like money, so it gets the paper's separators, not a `.replace(".", "٫")` at the call
    site with no language guard."""
    from app.shared.print_format import document_pct

    assert document_pct(33.34, EN) == "33.3"
    assert document_pct(0, EN) == "0.0"
    assert document_pct(33.34, AR) == "٣٣٫٣"
    assert document_pct(0, AR) == "٠٫٠"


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


def test_an_arabic_payslip_has_no_latin_digit_before_it_is_drawn():
    """The payslip's text is built in one place, so a Latin digit is caught there rather than by reading a PDF.

    The render stays the human check; this fails for the same reason and needs no PDF reader."""
    import re

    from app.modules.hr.payslip import payslip_blocks

    employee = {
        "name_ar": "د. أحمد حسن", "name_en": "Dr Ahmed Hassan", "role": "admin",
        "schedule": "Full Day (09:00 - 18:00)", "days_worked": 22, "hours": 176.5, "salary": 18000,
        "hourly_rate": 86.54, "regular_pay": 15230.77, "overtime_paid_hours": 4.5, "overtime_multiplier": 1.5,
        "overtime_pay": 584.15, "bonus_amount": 0, "allowance_amount": 1200, "insurance_employee": 1620,
        "income_tax": 0, "advance_lines": [], "late_count": 3, "late_minutes": 45, "early_leave_count": 1,
        "early_leave_minutes": 20, "absent_count": 2, "absence_pay": 1636.36,
    }
    texts = [label + " " + value for _heading, pairs in payslip_blocks(employee, True, "2026-11") for label, value in pairs]
    joined = "\n".join(texts)
    assert not re.search(r"[0-9]", joined), f"a Latin digit reached an Arabic payslip: {[t for t in texts if re.search(r'[0-9]', t)]}"
    # the figures are there, in the paper's form, and a clock time inside a schedule reads in the same digits
    assert any("٠٩:٠٠ - ١٨:٠٠" in t for t in texts), texts
    assert any("١٧٦٫٥٠" in t for t in texts), texts
    assert any("٣ مرة" in t for t in texts), texts
