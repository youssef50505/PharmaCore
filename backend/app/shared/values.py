"""Money and text values shared across the app: the exact Decimal helpers, money rounding and float display,
payment terms, and the CSV cell guard. Kept apart from the ORM helpers in services.py so modules that only need
these values (the PDF and Excel builders) can import them without the database side."""
import re
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP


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
    """Split `total` (money, 2 decimals) over `weights` in proportion to their size, to the piaster.

    Largest remainder: every share is its exact proportional amount cut down to whole piasters, and the piasters left
    over go to the shares with the biggest fractional part. So the shares always add up to `total` exactly AND no share
    is pushed above the line it belongs to. The old rule let the last line take "the rest", which is fine while the
    rest is small and goes negative when the amount is under a piaster per line: 0.06 over twelve 1.00 lines gave
    eleven 0.01 shares and a twelfth of -0.05, so one medicine read 1.05 against a 1.00 line (issue #1504).

    An amount carried on a whole invoice rather than on its lines is split this way everywhere it is read: the
    ETA receipt, the refund a return pays back, and the per-medicine reports."""
    weights = [D(w) for w in weights]
    weight_sum = sum(weights, Decimal("0"))
    total = money_round(D(total))
    if total == 0 or weight_sum == 0:
        return [Decimal("0") for _ in weights]
    # Work in whole piasters: exact shares as Decimals, then the integer part of each, then hand out what is left.
    cents = int((total / TWOPLACES).to_integral_value(rounding=ROUND_HALF_UP))
    exact = [Decimal(cents) * w / weight_sum for w in weights]
    # toward zero, so a credit spread over lines behaves like a charge
    whole = [int(e.to_integral_value(rounding=ROUND_DOWN)) for e in exact]
    left = cents - sum(whole)
    # Biggest fractional part first; on a tie the bigger line, then the earlier one, so the result is deterministic.
    order = sorted(range(len(weights)), key=lambda i: (-abs(exact[i] - whole[i]), -weights[i], i))
    step = 1 if left > 0 else -1
    for i in order[:abs(left)]:  # |left| is always under the number of lines: each fraction is under one piaster
        whole[i] += step
    return [Decimal(w) * TWOPLACES for w in whole]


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

