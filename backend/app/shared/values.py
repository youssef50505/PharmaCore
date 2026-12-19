"""Money and text values shared across the app: the exact Decimal helpers, money rounding and float display,
payment terms, and the CSV cell guard. Kept apart from the ORM helpers in services.py so modules that only need
these values (the PDF and Excel builders) can import them without the database side."""
import re
from decimal import Decimal
from decimal import ROUND_HALF_UP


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


def money_for_column(column, value) -> Decimal:
    """`value` as the exact Decimal the column it is going into can hold.

    A money value written through a float loses the digits the column was chosen to keep (#2543), and the columns do
    not all keep the same number: Money is two decimals and Price is four. The precision is read from the column's
    own SQLAlchemy type rather than chosen at each call site, so a caller cannot round a price to the cent by
    accident and a new column cannot be written at the wrong precision without changing this one function.
    """
    scale = getattr(getattr(column, "type", None), "scale", None)
    if scale is None:
        # loud, not quiet: a column whose scale cannot be read would keep whatever precision the value arrived with,
        # which is the same defect wearing a helper. Every money column declares Numeric(_, _), so this is a bug in
        # the call, not a case to guess at.
        raise ValueError(f"money_for_column needs a Numeric column with a scale, got {column!r}")
    return D(value).quantize(Decimal(1).scaleb(-int(scale)), rounding=ROUND_HALF_UP)


def allocate_money(total, weights) -> list[Decimal]:
    """Split `total` (money, 2 decimals) over `weights` in proportion to their size, in whole piastres, so the
    shares always add up to `total` exactly.

    Each line takes the floor of its exact share and the piastres left over go to the lines whose share was rounded
    furthest down (a tie goes to the later line, which is where the rest has always landed). Rounding every line on
    its own instead let the earlier shares add up to more than the amount being split, and the last line had to
    absorb the difference as a negative discount: 0.06 over twelve 1.00 lines gave eleven lines 0.01 and the
    twelfth -0.05, so the per-medicine report read that medicine at 1.05 on a line charged 1.00 (#1504).

    An amount carried on a whole invoice rather than on its lines is split this way everywhere it is read: the
    ETA receipt, the refund a return pays back, and the per-medicine reports. Every one of those splits weights by
    value - a line's net after the document's own discount, plus the VAT that line carried - so the parts add up to
    the document's own figure exactly. Two splits are not this one, on purpose, and they are the only two: a pack
    fraction inside a single line is split by quantity (`unit_cost_share`), and a refund is split over the payment
    rails the money came in on (`split_return_rails`).

    القاعدة: أي مبلغ على مستوى المستند بيتوزّع على سطوره بالنسبة لقيمتها - صافي السطر بعد خصم المستند نفسه، زائد
    الضريبة اللي اتحمّلتها السطور دي - فالأجزاء بتجمع على رقم المستند بالقرش. الاستثناءان الوحيدان، ومقصودان: كسر
    الوحدة جوّه السطر الواحد بيتوزّع بالكمية (`unit_cost_share`)، والمرتجع بيتوزّع على وسائل الدفع اللي الفلوس
    رجعت عليها (`split_return_rails`)."""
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


def gross_by_line(sale) -> dict:
    """The weight that spreads a bill's total over its lines: the line's net AFTER the invoice discount plus the VAT
    it carried.

    Adding `line_total` (the net before the discount) to `tax_amount` (charged on the net after it) made the weights
    sum to more than the bill, so every line took a share of a total smaller than its own weight and the difference
    moved between the taxed and the exempt pot - 0.59 of turnover on a 200.00 mixed bill discounted 20.00, with the
    bill still adding up (#1939). `line_net_after_discount` is the base the sale charged that VAT on, so the weights
    now sum to the bill exactly, and any invoice-level amount that is not a line's (a wallet fee) still pro-rates.
    """
    nets = line_net_after_discount(sale)
    return {it.id: nets.get(it.id, Decimal("0")) + D(str(getattr(it, "tax_amount", 0) or 0))
            for it in (getattr(sale, "items", None) or [])}


def paid_by_line(sale) -> dict:
    """What the customer paid for each line: the bill's total spread over the lines by `gross_by_line`.

    The line values alone do not add up to the total when the invoice carries a discount, and a line's share of a
    refund has to be a share of what was actually paid for it."""
    weights = gross_by_line(sale)
    weight_sum = sum(weights.values(), Decimal("0"))
    paid = D(str(getattr(sale, "total_amount", 0) or 0))
    if weight_sum <= Decimal("0"):
        return {}
    return {i: paid * w / weight_sum for i, w in weights.items()}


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
    the amount refunded.

    A return invoice names no sale of its own, and since #1992 its lines name the sale line they came back off: the
    tax is read from that line's own invoice, so a return made without the paper hands back the same VAT as one made
    with it (#2074)."""
    return sum((_refund_line_tax(ri, it, shares, line_sale, line_taxed)
                for ri, it, shares, line_sale, line_taxed in _refund_lines(ret, sale, sale_items)), Decimal("0"))


def _refund_lines(ret, sale, sale_items=None):
    """`(return line, the sale line it gives back, paid_by_line, that line's sale, sale has line tax)` per return line.

    The sale is resolved per line, not once for the return: a return invoice names no sale, and its lines can come
    off different invoices - a customer bringing back two boxes bought on two days has one return and two sale lines.
    """
    lines = list(getattr(sale, "items", None) or []) if sale is not None else []
    if sale_items is None:
        sale_items = {i.id: i for i in lines}
    by_sale: dict = {}

    def parts(line_sale):
        key = getattr(line_sale, "id", id(line_sale))
        if key not in by_sale:
            own = list(getattr(line_sale, "items", None) or [])
            by_sale[key] = (paid_by_line(line_sale),
                            sum((D(str(getattr(i, "tax_amount", 0) or 0)) for i in own), Decimal("0")) > Decimal("0"))
        return by_sale[key]

    for ri in ret.items:
        it = sale_items.get(ri.sale_item_id) if ri.sale_item_id else None
        if it is None and ri.sale_item_id:
            # a caller that did not hand the map in: the line still names its sale line, and that is what carries the
            # treatment and the VAT (one lazy read per line, and only when the map is missing)
            it = getattr(ri, "sale_item", None)
        line_sale = sale
        if line_sale is None and it is not None:
            line_sale = getattr(it, "sale", None)
        if line_sale is None:
            yield ri, it, {}, None, False
            continue
        shares, line_taxed = parts(line_sale)
        yield ri, it, shares, line_sale, line_taxed


def _refund_line_tax(ri, it, shares, sale, line_taxed) -> Decimal:
    """The VAT inside one returned line, the rule `refund_tax` applies line by line."""
    if it is None:
        # a line that names no sale line was priced at the till: the net it stored per unit is what is left of the
        # typed amount once the VAT inside it is taken out, so the tax is the rest (#2074 follow-up)
        net = D(str(getattr(ri, "unit_price", 0) or 0)) * D(str(getattr(ri, "quantity", 0) or 0))
        return money_round(max(Decimal("0"), D(str(ri.amount)) - net))
    if sale is None:
        # a return priced at the till with no invoice behind it: the VAT inside the amount is the line's own rate,
        # the same proportion `refund_gross_for_net` added to it when the till priced it (#2074)
        gross = D(str(getattr(it, "line_total", 0) or 0)) + D(str(getattr(it, "tax_amount", 0) or 0))
        return money_round(D(str(ri.amount)) * D(str(getattr(it, "tax_amount", 0) or 0)) / gross) if gross > 0 \
            else Decimal("0")
    if line_taxed:
        # the share is what the customer paid for that line when the return was posted, stored on the return line.
        # Reading it from the bill instead re-derives a posted document with today's rule: on a 192.60 bill the same
        # return read 12.60 of VAT under one split and 12.67 under the one before it, moving 0.07 between 2100 and
        # 4900 on a day that was already closed (#1939 follow-up). Rows written before the column have no share, and
        # they keep the old formula - nothing was stored for them and nothing is guessed.
        stored = getattr(ri, "paid_share", None)
        share = D(str(stored)) if stored is not None else shares.get(getattr(it, "id", None), Decimal("0"))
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
    # `_refund_lines` yields the sale each line came off as well (a return invoice can name lines from two
    # invoices), so the rule reads that sale, not the one the return happened to be opened against.
    return {ri.id: _refund_line_tax(ri, it, shares, line_sale, line_taxed)
            for ri, it, shares, line_sale, line_taxed in _refund_lines(ret, sale, sale_items)}


def refund_net_by_line(ret, sale, sale_items=None) -> dict:
    """Each returned line's value without VAT, keyed by return-line id: the line's own tax comes off, nothing else.

    A return hands back what was paid for the lines it gives back, and the VAT inside that is the VAT those lines
    carried, so an exempt line returned from a taxed bill gives back no VAT and its whole amount is revenue.
    Pro-rating the invoice's tax over the refund instead - the rule #1802 printed and #1927 took out of the VAT
    report - left a slice of the invoice's VAT on a line that carries none, and made the medicine report and the
    ledger disagree about one return."""
    taxes = refund_tax_by_line(ret, sale, sale_items)
    # Rounding each line on its own can leave the parts a piaster off the return itself, and the report has to net
    # to the same figure the ledger booked. The split is the repo's one rule for an amount that lives on a document
    # and not on its lines: weight by each line's own net and allocate in whole piastres, so the parts add up to the
    # return exactly (#1504, and the tie rule lands the spare piastre on the later line).
    exact = [D(str(ri.amount)) - taxes.get(ri.id, Decimal("0")) for ri in ret.items]
    refund = getattr(ret, "refund_amount", None)
    if refund is None:
        return {ri.id: money_round(value) for ri, value in zip(ret.items, exact)}
    target = money_round(D(str(refund))) - sum(taxes.values(), Decimal("0"))
    return {ri.id: share for ri, share in zip(ret.items, allocate_money(target, exact))}


def refund_net_by_treatment(ret, sale, sale_items=None) -> dict:
    """A refund's value without VAT, split by the treatment of the lines it gives back.

    The VAT report's base is net of refunds, and a refund leaves the bucket it came out of (#1915): giving back an
    exempt line lowers the exempt base and leaves the taxable one alone, where taking the whole refund off the
    taxable base would report a loss of taxable sales the shop never made. Each line's VAT is the same
    `_refund_line_tax` the ledger and the return JSON read, so the parts add up to the refund's own net."""
    out = {"shop": Decimal("0"), "exempt": Decimal("0"), "zero": Decimal("0")}
    for ri, it, shares, line_sale, line_taxed in _refund_lines(ret, sale, sale_items):
        treatment = refund_treatment(ri, it)
        if treatment not in out:
            treatment = "shop"
        out[treatment] += money_round(D(str(ri.amount))) - _refund_line_tax(ri, it, shares, line_sale, line_taxed)
    return out


def refund_net_by_sale_item(ret, sale, sale_items=None) -> dict:
    """Each returned line's value without VAT, keyed by the sale line it gives back (#2160).

    The monthly report needs the returns that came off the lines which carry no rate, one line at a time: a
    treatment-wide total cannot say how much of the rate-less base was given back, and the sheet prints that base
    beside the total it belongs to, so the two have to be on the same footing."""
    out = {}
    for ri, it, shares, line_sale, line_taxed in _refund_lines(ret, sale, sale_items):
        key = getattr(ri, "sale_item_id", None)
        if key is None:
            continue
        net = money_round(D(str(ri.amount))) - _refund_line_tax(ri, it, shares, line_sale, line_taxed)
        out[key] = out.get(key, Decimal("0")) + net
    return out


def refund_treatment(ri, it) -> str:
    """The bucket one returned line leaves: the treatment it was sold under.

    A line that names no sale line - a return entered at the pack's price, with no invoice to read - still has a
    medicine, and the catalogue knows its treatment. Reading it from there is what stops such a refund landing in the
    taxable base by default, which is a base that carries 14% tax the shop never charged (#2005)."""
    # a return line may name a sale line of another invoice (the till links the newest open line for the medicine),
    # so the line only speaks for this return when it is the same medicine: a sale line of something else must never
    # hand the return its treatment (#2122)
    same_medicine = it is not None and getattr(it, "medicine_id", None) == getattr(ri, "medicine_id", None)
    treatment = getattr(it, "tax_treatment", None) if same_medicine else None
    if not treatment:
        med = getattr(ri, "medicine", None)
        treatment = getattr(med, "tax_treatment", None) if med is not None else None
    return treatment or "shop"


def refund_gross_for_net(it, net_amount) -> Decimal:
    """A refund the till priced from the pack: the net it hands back plus the VAT that sale line carried on it.

    A return entered without the invoice has no paid share to read, so the till's own price stands (it is today's
    price of the pack, which is what the customer is quoted); what it must not do is hand back the net and leave the
    VAT on a sale that was reversed. The proportion is the line's own - its tax over its net - never the shop's
    current rate, which is not what the customer paid. `refund_tax` reads exactly this VAT back out of the amount,
    so the till, the ledger and both VAT reports print one figure."""
    net = D(str(getattr(it, "line_total", 0) or 0))
    if net <= 0:
        return money_round(D(net_amount))
    return money_round(D(net_amount) * (net + D(str(getattr(it, "tax_amount", 0) or 0))) / net)


def refund_tax_share_amount(refund_amount, sale_tax, sale_total) -> Decimal:
    """The tax inside one refund for a sale that stored no per-line tax: its tax pro-rated to the share returned.

    This is the rule for sales sold before the per-line columns existed (#1683), and it is the only name for it:
    `refund_tax` is what the ledger, the return JSON and the printed voucher read, and it falls back to this only
    when the sale has no line tax to read. Pro-rating an invoice figure over a mixed basket instead puts VAT on an
    exempt line - 14.00 x 100.00 / 214.00 = 6.54 on a line that carried none (#1802)."""
    total = D(sale_total)
    if total <= 0:
        return Decimal("0")
    return D(sale_tax) * D(refund_amount) / total


_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def digits_ar(value) -> str:
    """A count the way the Arabic screen writes it: ٣, not 3. Money has its own helper - it groups and keeps two
    decimals; a number of tablets, strips or boxes has neither."""
    return str(value).translate(_ARABIC_DIGITS)


_ARABIC_INDIC_MONEY = str.maketrans("0123456789.,", "٠١٢٣٤٥٦٧٨٩٫٬")


def money_ar(val) -> str:
    """Money as the Arabic screen writes it: ٦٨٫٠٠ - Arabic-Indic digits, the Arabic decimal and thousands marks, two
    decimals, grouped the way the front end groups it. A server-written Arabic sentence must not be the one place in
    the product where money reads 68.00 (#1489, #1516)."""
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

