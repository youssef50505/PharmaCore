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


def phone_key(phone: str) -> str:
    """The number itself, whatever the spelling: Arabic digits, spaces, dashes, +20 / 0020 all give the same key.

    Egyptians write the mobile on a form as "+20 0100 555 0101" as often as "0100 555 0101" - the country
    code and the trunk zero together. That is the same line, so the key drops the country code and keeps
    one leading zero whether or not the person typed it."""
    d = re.sub(r"\D", "", (phone or "").translate(_DIGITS))
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("20") and len(d) in (12, 13):  # +20 1xx xxx xxxx and +20 01xx xxx xxxx are both 01xx xxx xxxx
        rest = d[2:]
        d = rest if rest.startswith("0") else "0" + rest
    return d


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


# Phone numbers reach the pharmacy in many shapes: "0100 555 1234" from a paper file, "01005551234" from a
# call log, "+20 100 555 1234" from WhatsApp, "٠١٠٠٥٥٥١٢٣٤" typed on an Arabic keyboard. They are one line, so a
# search box that compares the raw text finds none of the other shapes.
_PHONE_SEPARATORS = (" ", "\u00a0", "-", "(", ")", "+", ".", "/")
_EGYPT_MOBILE = re.compile(r"^1\d{9}$")  # 100 555 1234: the same mobile without the leading zero


def phone_digits_column(column):
    """The phone column with its separators dropped, in SQL, so "0100 555 1234" compares like "01005551234"."""
    expr = func.coalesce(column, "")
    for ch in _PHONE_SEPARATORS:
        expr = func.replace(expr, ch, "")
    return expr


def phone_like_patterns(term: str) -> list:
    """LIKE patterns that find a phone number whatever shape it was typed or saved in.

    Empty for a term with fewer than 4 digits: a short number is a customer code, not a phone.
    Empty too when the term carries a letter: "مورد 0042" is a name with a number in it, and reading its
    digits as a phone made that search return every supplier whose number happens to contain 0042.
    """
    text = normalize_digits(term or "")
    compact = text
    for ch in _PHONE_SEPARATORS:
        compact = compact.replace(ch, "")
    if compact and not compact.isdigit():
        return []
    digits = re.sub(r"\D", "", text)
    if len(digits) < 4:
        return []
    variants = [digits]
    if digits.startswith("00"):  # 0020 100 ... is the same line as 20 100 ...
        variants.append(digits[2:])
    for v in list(variants):
        if v.startswith("0") and len(v) >= 10:  # local 0100... and international 20100...
            variants.append("20" + v[1:])
        if v.startswith("20") and len(v) == 12:  # international 20100... and local 0100...
            variants.append("0" + v[2:])
        if v.startswith("20") and len(v) == 13 and v[2] == "0":  # +20 written with the trunk zero kept: 20 0100...
            variants.append(v[2:])  # the local 0100...
        if _EGYPT_MOBILE.match(v):  # 100... and 0100...
            variants.append("0" + v)
    patterns = []
    for v in dict.fromkeys(variants):
        patterns.append(f"%{escape_like(v)}%")
        if any(c.isdigit() for c in v):  # the same number saved with Arabic-Indic digits
            patterns.append(f"%{escape_like(v.translate(_TO_INDIC))}%")
    return list(dict.fromkeys(patterns))
