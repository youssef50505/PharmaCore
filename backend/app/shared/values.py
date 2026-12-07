"""Money and text values shared across the app: the exact Decimal helpers, money rounding and float display,
payment terms, and the CSV cell guard. Kept apart from the ORM helpers in services.py so modules that only need
these values (the PDF and Excel builders) can import them without the database side."""
import re
from decimal import Decimal, ROUND_HALF_UP


TWOPLACES = Decimal("0.01")


MAX_TERMS_DAYS = 3650  # ten years: far beyond any real term, and a due date that always fits in a date


def payment_terms_days(terms: str) -> int:
    """'Net 30' -> 30, 'Net 45' -> 45, 'Cash on Delivery' -> 0 (due on receipt).
    A typo with a huge number is capped, so the payables aging never fails on a date overflow."""
    m = re.search(r"(\d+)", terms or "")
    return min(int(m.group(1)), MAX_TERMS_DAYS) if m else 0


def D(val) -> Decimal:
    """Exact Decimal conversion for financial arithmetic."""
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val or 0))


def money_round(val: Decimal) -> Decimal:
    return D(val).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def allocate_money(total, weights) -> list[Decimal]:
    """Split `total` (money, 2 decimals) over `weights` in proportion to their size, the last share taking the
    rounding rest so the shares always add up to `total` exactly.

    An amount carried on a whole invoice rather than on its lines is split this way everywhere it is read: the
    ETA receipt, the refund a return pays back, and the per-medicine reports."""
    weights = [D(w) for w in weights]
    weight_sum = sum(weights, Decimal("0"))
    total = money_round(D(total))
    if total == 0 or weight_sum == 0:
        return [Decimal("0") for _ in weights]
    parts: list[Decimal] = []
    given = Decimal("0")
    for i, w in enumerate(weights):
        share = money_round(total - given) if i == len(weights) - 1 else money_round(total * w / weight_sum)
        parts.append(share)
        given += share
    return parts


_ARABIC_INDIC_MONEY = str.maketrans("0123456789.,", "٠١٢٣٤٥٦٧٨٩٫٬")


def money_ar(val) -> str:
    """Money as the Arabic screen writes it: ٦٨٫٠٠ - Arabic-Indic digits, the Arabic decimal and thousands marks, two
    decimals, grouped the way the front end groups it. A server-written Arabic sentence must not be the one place in
    the product where money reads 68.00 (#1489)."""
    return f"{D(val):,.2f}".translate(_ARABIC_INDIC_MONEY)


def money_float(val: Decimal) -> float:
    f = float(money_round(val))
    return 0.0 if f == 0 else f  # a sub-mill rounding must not surface as -0.0 (a refund that exactly cancels a sale)


_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?$")


def sanitize_csv_cell(value) -> str:
    """Mitigate CSV / Excel Formula Injection (OWASP): prefix a cell that starts with = + - @ TAB CR with a
    single quote. Plain numbers such as -50.00 are left alone, so negative amounts stay numbers in Excel."""
    s = str(value if value is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r") and not _PLAIN_NUMBER.match(s):
        return f"'{s}"
    return s

