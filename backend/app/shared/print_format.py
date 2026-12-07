"""How a printed document writes a date and a sum, so the paper matches the screen it came from.

The rule, decided 2026-12-06 and not open for a lane to re-decide: paper is Arabic-Indic, data is data. A PDF or a
printed sheet writes money with Arabic-Indic digits and the Arabic separators (U+066C thousands, U+066B decimal),
dates day/month/year and months month/year. An xlsx keeps its amount cells numeric with the Latin decimal point - an
owner opens it to add a column up, and Arabic-Indic digits would make those cells text - with dates as real
date-formatted values in day/month/year so they sort, and its headers and labels in Arabic.

The Arabic UI shows ٤٦٠٫٠٠ and ٠٦/١٢/٢٠٢٦; a document that prints 460.00 or 2026-12-06 next to Arabic labels reads
as a different product bolted on. Arabic-Indic digits and day/month/year in Arabic, Latin and ISO for the machine.

Stored data prints as stored: a supplier's payment terms, a document number, a free-text note. Only labels, formats
and separators are localized, so the paper never disagrees with the record it came from.
"""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional, Union

ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def document_date(value: Optional[Union[date, datetime]], lang: str) -> str:
    """٠٦/١٢/٢٠٢٦ for a person, 2026-12-06 for a machine. Latin inside a hyphenated date breaks around
    neighbouring Arabic text in the PDF builder, so the Arabic form is day/month/year."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value[:19] if len(value) > 10 else value)
        except ValueError:
            return value
    text = f"{value.day:02d}/{value.month:02d}/{value.year}"
    return text.translate(ARABIC_DIGITS) if lang == "ar" else text


def document_datetime(value: Optional[datetime], lang: str) -> str:
    """A date and a clock time: ٠٦/١٢/٢٠٢٦ ٢١:٥٤ in Arabic, 2026-12-06 21:54 otherwise."""
    if not value:
        return ""
    clock_text = f"{value.hour:02d}:{value.minute:02d}"
    if lang == "ar":
        clock_text = clock_text.translate(ARABIC_DIGITS)
    return f"{document_date(value, lang)} {clock_text}".strip()


def document_money(value, lang: str) -> str:
    """١٬٢٠٠٫٥٠ in Arabic (Arabic-Indic digits, U+066C thousands, U+066B decimal), 1200.50 in English.

    The separators matter as much as the digits: the statement printed ٢٦٤٫٠٠ while the credit note printed ٢٦٤.٠٠
    beside the same Arabic digits, so one figure already looked like two different figures."""
    text = f"{Decimal(str(value or 0)):,.2f}"
    if lang != "ar":
        return text
    return text.replace(",", "\u066c").replace(".", "\u066b").translate(ARABIC_DIGITS)


def document_month(value, lang: str) -> str:
    """A payroll month: ١٢/٢٠٢٦ in Arabic, 2026-12 in English. Accepts "2026-12" or a date."""
    if not value:
        return ""
    if isinstance(value, str) and len(value) >= 7 and value[4] == "-":
        year, month = value[:4], value[5:7]
    else:
        year, month = f"{value.year:04d}", f"{value.month:02d}"
    text = f"{month}/{year}"
    return text.translate(ARABIC_DIGITS) if lang == "ar" else f"{year}-{month}"

def document_digits(text: str, lang: str) -> str:
    """A count, a percentage or a label's own figures in the paper's digits: ٥, ٣٦٫٥, ٥٥٣ on an Arabic sheet.

    Money goes through document_money, which also fixes the separators. This is for the other numbers a document
    prints - an invoice count, a margin percentage - so a sheet that reads ١٬٥٥٣٫١٥ does not put a Latin 5 beside it.
    """
    if lang != "ar" or not text:
        return text
    return str(text).translate(ARABIC_DIGITS)


def document_count(n, lang: str, *, ar_forms: tuple, en_forms: tuple, digits: bool = True) -> str:
    """A number and the noun it counts, in the form the language requires: 1 invoice, 3 invoices, ١ فاتورة,
    فاتورتان, ٣ فواتير, ١١ فاتورة.

    Arabic agrees the counted noun with the number in four ranges, not two: one singular, two dual (the dual word
    already carries the two, so it prints without a digit), three to ten the plural of paucity, and eleven upward the
    singular again - which is why "3 فاتورة" read as broken Arabic on the totals row (#1716). A hundred and its
    multiples take the singular too, so only the last two digits decide. English has one plural for everything above
    one, so it is passed as a pair.

    The digits follow the sheet: Arabic-Indic in Arabic, Latin in English, so a counted row never reads "3 فواتير"
    beside a money cell that says ١٥٬٣٠٠٫٩٥. The English pair stays Latin for the same reason (#1716, decided
    2026-12-07). A screen that already prints Latin digits passes digits=False and keeps them: there the fix is the
    word, not the numeral.

    ar_forms: (singular, dual, few, many) - (فاتورة, فاتورتان, فواتير, فاتورة)
    en_forms: (singular, plural) - (invoice, invoices)
    """
    n = int(n)
    if lang != "ar":
        singular, plural = en_forms
        return f"{n} {singular if n == 1 else plural}"
    singular, dual, few, many = ar_forms
    number = (lambda value: document_digits(str(value), lang)) if digits else str
    if n == 1:
        return f"{number(1)} {singular}"
    if n == 2:
        return dual
    return f"{number(n)} {few if 3 <= n % 100 <= 10 else many}"
