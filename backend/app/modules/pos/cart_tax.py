"""The cart's tax, one rule for the quote and the charge (#2208).

A parked cart is quoted a total on the till, and `POST /api/sales` collects one for the same cart. Both figures come
from `cart_tax` here, so they cannot drift apart: a line carries the rate only when its own `tax_treatment` says so,
and the invoice discount is spread over the lines before tax so each line's tax stands on its own (#1683).
"""

from decimal import Decimal
from app.shared.services import D, allocate_money, money_round


def allocate_by_weight(total: Decimal, weights: list) -> list:
    """Split `total` over `weights` with `allocate_money`, but never hand a share to a zero weight.

    A line discounted to nothing, or an exempt line in a mixed basket, has no taxable amount: it takes zero, and the
    rounding remainder goes to the last line that does have one (#1683)."""
    out = [Decimal("0")] * len(weights)
    positive = [i for i, w in enumerate(weights) if D(w) > 0]
    if not positive or D(total) == 0:
        return out
    parts = allocate_money(D(total), [D(weights[i]) for i in positive])
    for i, part in zip(positive, parts):
        out[i] = part
    return out


def cart_tax(line_nets: list, treatments: list, invoice_discount, rate: Decimal) -> tuple:
    """(taxable, tax, one tax figure per line) for a cart priced at `rate`.

    `line_nets` is each line after its own discount and before the invoice discount; `treatments` is each line's
    `tax_treatment`, where only "shop" carries the rate. A basket entirely at the shop rate keeps the invoice figure
    it had before this rule, and its line taxes are an allocation of that figure so they still add up to it."""
    nets = [max(Decimal("0"), money_round(D(n))) for n in line_nets]
    total_nets = money_round(sum(nets, Decimal("0")))
    discount = min(money_round(D(invoice_discount)), total_nets)
    taxable = max(Decimal("0"), money_round(total_nets - discount))
    shares = allocate_by_weight(discount, nets)
    line_taxable = [max(Decimal("0"), net - share) for net, share in zip(nets, shares)]
    if all(t == "shop" for t in treatments):
        tax = money_round(taxable * (D(rate) / Decimal("100")))
        return taxable, tax, allocate_by_weight(tax, line_taxable)
    line_taxes = [money_round(net * (D(rate) if t == "shop" else Decimal("0")) / Decimal("100"))
                  for net, t in zip(line_taxable, treatments)]
    return taxable, money_round(sum(line_taxes, Decimal("0"))), line_taxes
