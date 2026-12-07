"""One rule for a basket's VAT, shared by the till's estimate and the sale it becomes (#2208).

The estimate and the sale each held their own copy of this arithmetic, and the two copies agreed only for as long as
every line carried the same treatment. The moment a line could be exempt, the parked cart priced the whole basket at
the shop rate while the sale charged per line: the customer was shown 155.04 and charged 136. Both call
`invoice_tax` now, so they cannot disagree without a test failing.
"""
from decimal import Decimal
from typing import List, Sequence

from app.shared.services import D, allocate_money, money_round


def allocate_by_weight(total: Decimal, weights: Sequence) -> List[Decimal]:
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


def invoice_tax(line_nets: Sequence, treatments: Sequence[str], invoice_discount, rate_pct) -> tuple:
    """The bill's taxable amount, its VAT, and each line's share of that VAT.

    The invoice discount is spread over the lines before tax, so a line's tax stands on its own net. A basket that is
    entirely at the shop rate keeps the invoice figure exactly, and the line taxes are an allocation of it so they
    still add up to it. A basket with an exempt line charges each taxable line on its own net and the exempt line
    nothing: the two are different supplies and the totals have to say so.
    """
    line_nets = [D(n) for n in line_nets]
    taxable = max(Decimal("0"), money_round(sum(line_nets, Decimal("0"))) - D(invoice_discount))
    shares = allocate_by_weight(D(invoice_discount), line_nets)
    line_taxable = [max(Decimal("0"), net - share) for net, share in zip(line_nets, shares)]
    if all(t == "shop" for t in treatments):
        tax_amount = money_round(taxable * (D(rate_pct) / Decimal("100")))
        return taxable, tax_amount, allocate_by_weight(tax_amount, line_taxable)
    line_taxes = [money_round(net * (D(rate_pct) if t == "shop" else Decimal("0")) / Decimal("100"))
                  for net, t in zip(line_taxable, treatments)]
    return taxable, money_round(sum(line_taxes, Decimal("0"))), line_taxes
