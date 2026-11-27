"""Shared search helpers for server-side search boxes.

normalize_query: trim, collapse spaces, turn Arabic-Indic and Persian digits into ASCII digits
(stored numbers are ASCII, so a person typing ١٢٣ must still find 123).
escape_like: make a user string literal inside a LIKE pattern (use with escape="\\")."""
import re

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SPACES = re.compile(r"\s+")


def normalize_digits(text: str) -> str:
    return (text or "").translate(_DIGITS)


def normalize_query(text) -> str:
    return _SPACES.sub(" ", normalize_digits(text or "")).strip()


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
