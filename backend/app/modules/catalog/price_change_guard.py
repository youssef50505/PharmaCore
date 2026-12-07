"""The selling-price limit, kept at this import path for the code that already reads it.

The rule itself lives in `app/shared/pricing.py`, next to `set_selling_price`, because the guard is on the field and
not on one gateway: the medicine form, the CSV import and receiving a purchase order all move a selling price, and a
rule that only one of them can reach is a rule the other two walk around (#1973).
"""
from app.shared.pricing import (  # noqa: F401  (re-exported: callers and tests import these names here)
    DEFAULT_LIMIT_PCT,
    MAX_LIMIT_PCT,
    MIN_LIMIT_PCT,
    SETTING_KEY,
    change_pct,
    check,
    limit_pct,
)
