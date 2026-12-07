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
    """Split `total` (money, 2 decimals) over `weights` in proportion to their size, in whole piastres, so the
    shares always add up to `total` exactly.

    Each line takes the floor of its exact share and the piastres left over go to the lines whose share was rounded
    furthest down (a tie goes to the later line, which is where the rest has always landed). Rounding every line on
    its own instead let the earlier shares add up to more than the amount being split, and the last line had to
    absorb the difference as a negative discount: 0.06 over twelve 1.00 lines gave eleven lines 0.01 and the
    twelfth -0.05, so the per-medicine report read that medicine at 1.05 on a line charged 1.00 (#1504).

    An amount carried on a whole invoice rather than on its lines is split this way everywhere it is read: the
    ETA receipt, the refund a return pays back, and the per-medicine reports."""
    weights = [D(w) for w in weights]
    weight_sum = sum(weights, Decimal("0"))
    total = money_round(D(total))
    if total == 0 or weight_sum == 0:
        return [Decimal("0") for _ in weights]
    sign = Decimal("-1") if total < 0 else Decimal("1")
    amount = abs(total)
    piastres = int(amount / TWOPLACES)
    exact = [amount * w / weight_sum for w in weights]
    shares = [int(share / TWOPLACES) for share in exact]  # the floor: both are non-negative here
    left = piastres - sum(shares)
    if left > 0:
        # The lines rounded down the most take the remaining piastres; on an exact tie the later line takes it.
        order = sorted(range(len(weights)), key=lambda i: (exact[i] - shares[i] * TWOPLACES, i), reverse=True)
        for i in order[:left]:
            shares[i] += 1
    parts = [sign * (share * TWOPLACES) for share in shares]
    return [part if part != 0 else Decimal("0") for part in parts]  # no -0.00 in a report cell


def refund_tax_share(refund_amount, sale_tax, sale_total) -> Decimal:
    """The tax inside one refund, for a sale that stored no per-line tax: its tax pro-rated to the share returned.

    This is the rule for sales sold before the per-line columns existed (#1683). It is no longer the primary one:
    pro-rating an invoice figure over a mixed basket puts VAT on an exempt line (14.00 x 100.00 / 214.00 = 6.54 on a
    line that carried none, #1802). `refund_tax` below is what the ledger, the return JSON and the printed voucher
    read, and it falls back to this only when the sale has no line tax to read."""
    total = D(sale_total)
    if total <= 0:
        return Decimal("0")
    return D(sale_tax) * D(refund_amount) / total


def paid_by_line(sale) -> dict:
    """What the customer paid for each line: the bill's total spread over the lines by their gross (net plus that
    line's own VAT). The line values alone do not add up to the total when the invoice carries a discount, and a
    line's share of a refund has to be a share of what was actually paid for it."""
    lines = list(getattr(sale, "items", None) or [])
    weights = [(it.id, D(str(getattr(it, "line_total", 0) or 0)) + D(str(getattr(it, "tax_amount", 0) or 0)))
               for it in lines]
    weight_sum = sum((w for _i, w in weights), Decimal("0"))
    paid = D(str(getattr(sale, "total_amount", 0) or 0))
    if weight_sum <= Decimal("0"):
        return {}
    return {i: paid * w / weight_sum for i, w in weights}


def line_net_after_discount(sale) -> dict:
    """Each line's net after its share of the invoice discount: the base that line's VAT was charged on.

    The sale spreads the invoice discount over the lines by their net before tax, and charges each line's VAT on what
    is left (#1683). Summing `line_total` next to `tax_amount` instead puts turnover and VAT on two different bases -
    100.00 of turnover against 12.60 of VAT on a 30.00 discount is 12.6% on a 14% sale (#1942). The discount is the
    difference between the lines' own net and the invoice's net (`total_amount - tax_amount`), allocated the way the
    sale allocated it, so the parts add up to the invoice's net and nothing is left to guess.
    """
    lines = list(getattr(sale, "items", None) or [])
    if not lines:
        return {}
    nets = [max(Decimal("0"), D(str(getattr(it, "line_total", 0) or 0))) for it in lines]
    net_subtotal = sum(nets, Decimal("0"))
    invoice_net = D(str(getattr(sale, "total_amount", 0) or 0)) - D(str(getattr(sale, "tax_amount", 0) or 0))
    discount = net_subtotal - invoice_net
    shares = [Decimal("0")] * len(lines)
    positive = [i for i, net in enumerate(nets) if net > 0]
    if discount > 0 and positive:
        for i, part in zip(positive, allocate_money(discount, [nets[i] for i in positive])):
            shares[i] = part
    return {it.id: money_round(max(Decimal("0"), net - share)) for it, net, share in zip(lines, nets, shares)}


def refund_tax(ret, sale, sale_items=None) -> Decimal:
    """The VAT inside one refund: one rule for the ledger and the return JSON.

    A sale records each line's own tax, and an exempt line carries none, so a refund gives back the returned lines'
    shares of that tax: returning an exempt medicine hands back no VAT even when the rest of the bill carried 14%.
    Sales from before the per-line columns stored no line tax, and keep the older rule: the sale's tax pro-rated to
    the amount refunded."""
    if sale is None:
        return Decimal("0")
    return sum((_refund_line_tax(ri, it, shares, sale, line_taxed)
                for ri, it, shares, line_taxed in _refund_lines(ret, sale, sale_items)), Decimal("0"))


def _refund_lines(ret, sale, sale_items=None):
    """`(return line, the sale line it gives back, paid_by_line, sale has line tax)` for each line of a return."""
    lines = list(getattr(sale, "items", None) or [])
    if sale_items is None:
        sale_items = {i.id: i for i in lines}
    line_taxed = sum((D(str(getattr(it, "tax_amount", 0) or 0)) for it in lines), Decimal("0")) > Decimal("0")
    shares = paid_by_line(sale)
    for ri in ret.items:
        yield ri, (sale_items.get(ri.sale_item_id) if ri.sale_item_id else None), shares, line_taxed


def _refund_line_tax(ri, it, shares, sale, line_taxed) -> Decimal:
    """The VAT inside one returned line, the rule `refund_tax` applies line by line."""
    if it is None:
        return Decimal("0")
    if line_taxed:
        share = shares.get(getattr(it, "id", None), Decimal("0"))
        if share <= Decimal("0"):
            return Decimal("0")
        # the returned amount is tax-inclusive, so the share is taken against what the customer paid for
        # that line: 14.00 of VAT on a line paid 114.00 comes back as 14.00, not 15.96
        return money_round(D(str(it.tax_amount or 0)) * D(str(ri.amount)) / share)
    if D(str(getattr(sale, "total_amount", 0) or 0)) > Decimal("0"):
        return refund_tax_share_amount(ri.amount, sale.tax_amount, sale.total_amount)
    return Decimal("0")


def refund_tax_by_line(ret, sale, sale_items=None) -> dict:
    """The VAT inside each returned line, keyed by return-line id: `refund_tax` is the sum of these.

    A sale records each line's own tax, and an exempt line carries none, so a refund gives back the returned lines'
    shares of that tax: returning an exempt medicine hands back no VAT even when the rest of the bill carried 14%.
    The rule itself lives in `_refund_line_tax`; this says the same rule per line, which is what the medicine report
    needs to take a return's own VAT off instead of a share of the invoice's (#1950)."""
    if sale is None:
        return {ri.id: Decimal("0") for ri in ret.items}
    return {ri.id: _refund_line_tax(ri, it, shares, sale, line_taxed)
            for ri, it, shares, line_taxed in _refund_lines(ret, sale, sale_items)}


def refund_net_by_line(ret, sale, sale_items=None) -> dict:
    """Each returned line's value without VAT, keyed by return-line id: the line's own tax comes off, nothing else.

    A return hands back what was paid for the lines it gives back, and the VAT inside that is the VAT those lines
    carried, so an exempt line returned from a taxed bill gives back no VAT and its whole amount is revenue.
    Pro-rating the invoice's tax over the refund instead - the rule #1802 printed and #1927 took out of the VAT
    report - left a slice of the invoice's VAT on a line that carries none, and made the medicine report and the
    ledger disagree about one return."""
    taxes = refund_tax_by_line(ret, sale, sale_items)
    return {ri.id: money_round(D(str(ri.amount))) - taxes.get(ri.id, Decimal("0")) for ri in ret.items}


def refund_net_by_treatment(ret, sale, sale_items=None) -> dict:
    """A refund's value without VAT, split by the treatment of the lines it gives back.

    The VAT report's base is net of refunds, and a refund leaves the bucket it came out of (#1915): giving back an
    exempt line lowers the exempt base and leaves the taxable one alone, where taking the whole refund off the
    taxable base would report a loss of taxable sales the shop never made. Each line's VAT is the same
    `_refund_line_tax` the ledger and the return JSON read, so the parts add up to the refund's own net."""
    out = {"shop": Decimal("0"), "exempt": Decimal("0"), "zero": Decimal("0")}
    if sale is None:
        return out
    for ri, it, shares, line_taxed in _refund_lines(ret, sale, sale_items):
        treatment = (getattr(it, "tax_treatment", None) or "shop") if it is not None else "shop"
        if treatment not in out:
            treatment = "shop"
        out[treatment] += money_round(D(str(ri.amount))) - _refund_line_tax(ri, it, shares, sale, line_taxed)
    return out


def refund_tax_share_amount(refund_amount, sale_tax, sale_total) -> Decimal:
    """The sale's tax pro-rated to the amount refunded: the rule for sales that predate per-line VAT."""
    total = D(sale_total)
    if total <= 0:
        return Decimal("0")
    return D(sale_tax) * D(refund_amount) / total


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

