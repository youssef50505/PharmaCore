"""Official (public) price rules. Pure functions on Decimals.

Egyptian pharmacies may not sell above the official public price. So:
  * the official price is stored on its own (`official_price`), next to what the pharmacy actually charges;
  * a selling price that FOLLOWED the official price keeps following it;
  * a selling price ABOVE the new official price is capped to it;
  * a selling price BELOW the official price (the pharmacy gives a discount) is left alone;
  * batches already on the shelf keep their own price on an increase (the box carries the old price),
    and are capped on a decrease.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

ZERO = Decimal("0")


@dataclass
class PriceChange:
    old_official: Optional[Decimal]
    new_official: Decimal
    old_selling: Decimal
    new_selling: Decimal
    pct: Optional[Decimal]        # change of the official price in percent, None when there was no old one
    selling_rule: str             # follows | capped | kept | set
    selling_only: bool = False    # the file moved the shelf price and left the official one alone (#2383)

    @property
    def official_changed(self) -> bool:
        if self.selling_only:
            return False
        return self.old_official is None or self.old_official != self.new_official

    @property
    def selling_changed(self) -> bool:
        return self.old_selling != self.new_selling


def selling_after(old_official: Optional[Decimal], old_selling: Decimal, new_official: Decimal) -> tuple[Decimal, str]:
    if not old_selling or old_selling <= ZERO:
        return new_official, "set"
    if old_official is not None and old_selling == old_official:
        return new_official, "follows"
    if old_selling > new_official:
        return new_official, "capped"
    return old_selling, "kept"


def plan_price_change(old_official: Optional[Decimal], old_selling: Decimal, new_official: Decimal) -> PriceChange:
    new_selling, rule = selling_after(old_official, old_selling, new_official)
    pct = None
    if old_official is not None and old_official > ZERO:
        pct = ((new_official - old_official) / old_official * 100).quantize(Decimal("0.1"))
    return PriceChange(old_official, new_official, old_selling, new_selling, pct, rule)


def is_large(change: PriceChange, max_pct: int) -> bool:
    return change.pct is not None and abs(change.pct) > max_pct
