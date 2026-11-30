"""Shared search helpers for server-side search boxes.

normalize_query: trim, collapse spaces, turn Arabic-Indic and Persian digits into ASCII digits
(stored numbers are ASCII, so a person typing ١٢٣ must still find 123).
escape_like: make a user string literal inside a LIKE pattern (use with escape="\\")."""
import re

from sqlalchemy import func

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SPACES = re.compile(r"\s+")


def normalize_digits(text: str) -> str:
    return (text or "").translate(_DIGITS)


def normalize_query(text) -> str:
    return _SPACES.sub(" ", normalize_digits(text or "")).strip()


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# Arabic spelling variants people mix when typing: alef forms, final ya, ta marbuta, tatweel and short vowels.
_AR_MAP = {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ـ": ""}
_AR_MAP.update({c: "" for c in "\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0670"})
_AR_TABLE = str.maketrans(_AR_MAP)


def fold_arabic(text: str) -> str:
    """Make أسبرين, اسبرين and أَسْبِرِين the same string (and ة/ه, ى/ي), so Arabic search finds all spellings."""
    return (text or "").translate(_AR_TABLE)


def fold_arabic_column(column):
    """The same folding in SQL (nested replace, works on SQLite and PostgreSQL) for use with fold_arabic(term)."""
    expr = func.coalesce(column, "")
    for src, dst in _AR_MAP.items():
        expr = func.replace(expr, src, dst)
    return expr
