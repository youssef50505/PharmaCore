"""Shared search helpers for server-side search boxes.

normalize_query: trim, collapse spaces, turn Arabic-Indic and Persian digits into ASCII digits
(stored numbers are ASCII, so a person typing ١٢٣ must still find 123).
escape_like: make a user string literal inside a LIKE pattern (use with escape="\\")."""
import re

from sqlalchemy import func, or_

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SPACES = re.compile(r"\s+")
# Direction marks and zero-width characters come along when a name is copied from a chat or a PDF. They are invisible
# in the box but make "فيتامين ‏ج" miss "فيتامين ج".
_INVISIBLE = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def normalize_digits(text: str) -> str:
    return (text or "").translate(_DIGITS)


def strip_invisible(text) -> str:
    """Remove direction marks and zero-width characters (RLM/LRM, ZWSP, BOM...) that pasted Arabic text often carries."""
    return _INVISIBLE.sub("", text or "")


def normalize_query(text) -> str:
    return _SPACES.sub(" ", _INVISIBLE.sub("", normalize_digits(text or ""))).strip()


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


_TO_INDIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def fold_like_patterns(term: str) -> list:
    """LIKE patterns for a folded Arabic column. The SQL fold chain must stay short (SQLite before 3.38 stops at about
    28 nested calls with "parser stack overflow"), so the two spellings the chain does not fold are tried as extra
    patterns instead: Arabic-Indic digits (a name saved as "أموكسيسيلين ٥٠٠" is found by typing 500) and ڤ/ف (typing
    either one finds both, in any mix when the term has up to 3 of them)."""
    base = fold_arabic(term).replace("ڤ", "ف")
    forms = [base]
    if any(c.isdigit() for c in base):
        forms.append(base.translate(_TO_INDIC))
    n = base.count("ف")
    if 0 < n <= 3:
        out = []
        for f in forms:
            parts = f.split("ف")
            for mask in range(2 ** n):
                r = parts[0]
                for i in range(n):
                    r += ("ڤ" if mask >> i & 1 else "ف") + parts[i + 1]
                out.append(r)
        forms = out
    elif n > 3:
        forms += [f.replace("ف", "ڤ") for f in forms]
    return [f"%{escape_like(f)}%" for f in dict.fromkeys(forms)]


def fold_match(column, term: str):
    """Case-insensitive folded match of `column` against `term` in every spelling `fold_like_patterns` lists."""
    return or_(*[fold_arabic_column(column).ilike(p, escape="\\") for p in fold_like_patterns(term)])
