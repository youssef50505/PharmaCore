"""Build ETA Retail Receipt v1.2 documents from sales and returns.

Pure functions: no database writes, no network. The caller supplies the POS chain value
(`previous_uuid`) and the config. Rules followed:
  - Document structure:  https://sdk.invoicing.eta.gov.eg/documents/retail-receipt-v1-2/
  - Return structure:    https://sdk.invoicing.eta.gov.eg/documents/retail-return-receipt-v1-2/
  - Calculations:        https://sdk.invoicing.eta.gov.eg/main-calculations/
  - UUID and QR content: https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Optional

from app.core import clock
from app.modules.finance import einvoice_codes as codes
from app.modules.finance.einvoice_config import EtaConfig
from app.modules.finance.einvoice_serialization import receipt_uuid
from app.shared.services import D, allocate_money, money_round

ZERO = Decimal("0")
_PLACES5 = Decimal("0.00001")


class ReceiptBuildError(ValueError):
    """The sale cannot become a valid receipt yet. `problems` lists what to fix."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class LineBase:
    """One receipt line before it becomes ETA item data (all money Decimal, in EGP)."""

    internal_code: str
    description: str
    item_type: str
    item_code: str
    unit_type: str
    quantity: Decimal
    unit_price: Decimal
    pre_net: Decimal  # value after the line discount, before the invoice-level discount
    net: Decimal  # taxable base: pre_net minus this line's share of the invoice discount
    tax: Decimal  # VAT amount on this line
    # The VAT treatment the line was sold under (#1683), snapshotted on the sale item. None on a line sold before
    # per-line VAT: the document then falls back to the invoice's effective rate, as it always did.
    rate: Optional[Decimal] = None
    treatment: Optional[str] = None
    reason: Optional[str] = None  # why the line had that treatment; a zero rate needs it to be declarable


def utc_iso(local_naive: datetime) -> str:
    """The app stores naive Cairo wall time. ETA wants UTC."""
    aware = local_naive.replace(tzinfo=clock.APP_TZ)
    return aware.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def qr_content(cfg: EtaConfig, uuid: str, issued_iso_utc: str, total: Decimal) -> str:
    """Text for the QR code printed on the receipt: a link to the receipt in the ETA portal.

    Format from the ETA FAQ: {portal}/receipts/search/{UUID}/share/{date time UTC}#Total:{total},IssuerRIN:{rin}
    The FAQ example writes the time to the minute and the total with 3 decimals; both are copied here.
    """
    stamp = issued_iso_utc[:16] + "Z"
    return f"{cfg.urls['portal']}/receipts/search/{uuid}/share/{stamp}#Total:{money_round(total):.3f},IssuerRIN:{cfg.rin}"


# What identifies a line to ETA, in the order the tax authority reads it: the EGS tax code is the item's tax
# identifier, the GTIN is a commercial barcode. The order is this tuple, not the order two `if`s happen to be written
# in (#1846): the first identifier the item has wins, and an item that carries both is an EGS item.
ITEM_IDENTITIES = (
    ("EGS", "egs_tax_code"),
    ("GS1", "barcode"),
)


def _looks_like_gtin(value: str) -> bool:
    """A GTIN is digits, in one of the four published lengths. Anything else in `barcode` is not one."""
    return value.isdigit() and len(value) in (8, 12, 13, 14)


def _item_identity(med: Any, medicine_id: Any, rin: str) -> tuple[str, str, Optional[str]]:
    """(item_type, item_code, problem).

    An EGS code is taken as it is stored. Its shape is ETA's business, not this builder's: an item that carries one is
    a complete item, and refusing it here refused a legitimate sale's paper because the code did not start with the
    prefix this function used to require (#1846). A GTIN is used only when the item has no EGS code at all.
    """
    for item_type, attr in ITEM_IDENTITIES:
        value = (getattr(med, attr, "") or "").strip()
        if not value:
            continue
        if item_type == "GS1" and not _looks_like_gtin(value):
            continue
        return item_type, value, None
    name = getattr(med, "name_en", "") or str(medicine_id)
    return "", "", f"medicine '{name}' has no ETA item code (EGS code or GTIN barcode)"


def _line_to_item(line: LineBase, rate: Decimal) -> dict[str, Any]:
    qty = line.quantity
    unit_price = line.unit_price.quantize(_PLACES5)
    total_sale = (qty * unit_price).quantize(_PLACES5)
    commercial = total_sale - line.pre_net
    if commercial < ZERO:
        # Rounding of the unit price made the gross smaller than the line value. Price the line exactly.
        unit_price = (line.pre_net / qty).quantize(_PLACES5)
        total_sale = (qty * unit_price).quantize(_PLACES5)
        commercial = max(ZERO, total_sale - line.pre_net)
    addl = line.pre_net - line.net
    net_sale = total_sale - commercial - addl
    item: dict[str, Any] = {
        "internalCode": line.internal_code[:50],
        "description": line.description[:500],
        "itemType": line.item_type,
        "itemCode": line.item_code,
        "unitType": line.unit_type,
        "quantity": qty,
        "unitPrice": unit_price,
        "netSale": net_sale,
        "totalSale": total_sale,
        "total": net_sale + line.tax,
    }
    if commercial > ZERO:
        item["commercialDiscountData"] = [{"amount": commercial, "description": "Line discount"}]
    if addl > ZERO:
        item["additionalCommercialDiscount"] = {"amount": addl, "description": "Invoice discount"}
    # An exempt or zero-rated line declares itself too: ETA wants the tax block with its own rate, and a line that is
    # silently absent from it is a line the authority cannot see was exempt on purpose (#1683).
    if line.tax > ZERO or line.treatment in ("exempt", "zero"):
        subtype = codes.vat_subtype(line.treatment, line.reason)
        if subtype is None:
            # ETA's table has no code for this line's treatment and reason. Sending it as general item sales would
            # declare the opposite of what the shop did; a refused receipt is the honest answer (#2188).
            raise ReceiptBuildError([
                f"line '{line.description}' has a VAT treatment ETA has no code for: "
                f"treatment={line.treatment!r}, reason={line.reason!r}. Set the item's VAT treatment on the catalogue "
                f"item (exempt for an exempt good, or a reason ETA names - zero_rated_export for an export), then "
                f"print the receipt again."
            ])
        use_rate = line.rate if line.rate is not None else rate
        item["taxableItems"] = [
            {"taxType": codes.TAX_TYPE_VAT, "amount": line.tax, "subType": subtype, "rate": use_rate}
        ]
    return item


def _assemble(
    *,
    cfg: EtaConfig,
    lines: list[LineBase],
    rate: Decimal,
    issued_at: datetime,
    receipt_number: str,
    previous_uuid: str,
    receipt_type: str,
    payment_method: str,
    delivery_mode: str,
    buyer_name: str,
    buyer_phone: str,
    reference_uuid: str = "",
    reference_old_uuid: str = "",
    currency: str = "EGP",
) -> dict[str, Any]:
    items = [_line_to_item(line, rate) for line in lines]
    total_sales = sum((i["totalSale"] for i in items), ZERO)
    commercial = sum((a["amount"] for i in items for a in i.get("commercialDiscountData", [])), ZERO)
    commercial += sum((i["additionalCommercialDiscount"]["amount"] for i in items if "additionalCommercialDiscount" in i), ZERO)
    net_amount = sum((i["netSale"] for i in items), ZERO)
    total_amount = sum((i["total"] for i in items), ZERO)
    tax_total = sum((t["amount"] for i in items for t in i.get("taxableItems", [])), ZERO)

    header: dict[str, Any] = {
        "dateTimeIssued": utc_iso(issued_at),
        "receiptNumber": receipt_number[:50],
        "uuid": "",
        "previousUUID": previous_uuid,
    }
    if reference_uuid:
        header["referenceUUID"] = reference_uuid
    if reference_old_uuid:
        header["referenceOldUUID"] = reference_old_uuid
    header["currency"] = currency
    header["orderdeliveryMode"] = delivery_mode

    buyer: dict[str, Any] = {"type": codes.BUYER_TYPE_PERSON}
    if buyer_name:
        buyer["name"] = buyer_name[:100]
    if buyer_phone:
        buyer["mobileNumber"] = buyer_phone[:30]

    address: dict[str, Any] = {
        "country": "EG",
        "governate": cfg.governorate,
        "regionCity": cfg.region_city,
        "street": cfg.street[:200],
        "buildingNumber": cfg.building_number,
    }
    if cfg.postal_code:
        address["postalCode"] = cfg.postal_code

    doc: dict[str, Any] = {
        "header": header,
        "documentType": {"receiptType": receipt_type, "typeVersion": codes.TYPE_VERSION},
        "seller": {
            "rin": cfg.rin,
            "companyTradeName": "",  # filled by the caller-facing wrapper below
            "branchCode": cfg.branch_code,
            "branchAddress": address,
            "deviceSerialNumber": cfg.pos_serial,
            "activityCode": cfg.activity_code,
        },
        "buyer": buyer,
        "itemData": items,
        "totalSales": total_sales,
    }
    if commercial > ZERO:
        doc["totalCommercialDiscount"] = commercial
    doc["netAmount"] = net_amount
    doc["totalAmount"] = total_amount
    if tax_total > ZERO:
        doc["taxTotals"] = [{"taxType": codes.TAX_TYPE_VAT, "amount": tax_total}]
    doc["paymentMethod"] = payment_method
    return doc


def _finish(doc: dict[str, Any], seller_name: str) -> dict[str, Any]:
    doc["seller"]["companyTradeName"] = seller_name[:200]
    doc["header"]["uuid"] = receipt_uuid(doc)
    return doc


def _seller_name(settings: dict[str, str]) -> str:
    return (settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en") or "").strip()


def _buyer_from_sale(sale: Any) -> tuple[str, str]:
    cust = getattr(sale, "customer", None)
    name = (sale.customer_name or "").strip() or (((cust.name_ar or cust.name_en) if cust else "") or "").strip()
    phone = (sale.customer_phone or "").strip() or (((cust.phone if cust else "") or "")).strip()
    return name, phone


def _check_common(cfg: EtaConfig, settings: dict[str, str], problems: list[str]) -> None:
    problems.extend(f"missing setting: {m}" for m in cfg.missing_for_building())
    if not _seller_name(settings):
        problems.append("missing setting: pharmacy_name_ar or pharmacy_name_en")


def build_sale_receipt(
    sale: Any,
    cfg: EtaConfig,
    settings: dict[str, str],
    previous_uuid: str,
    reference_old_uuid: str = "",
) -> dict[str, Any]:
    """Receipt document for a completed sale. Raises ReceiptBuildError when data is missing or inconsistent."""
    problems: list[str] = []
    _check_common(cfg, settings, problems)
    sale_items = list(sale.items or [])
    if not sale_items:
        problems.append("sale has no items")
    if len(sale_items) > codes.MAX_LINES_PER_RECEIPT:
        problems.append(f"more than {codes.MAX_LINES_PER_RECEIPT} lines")

    pre_nets: list[Decimal] = []
    partial: list[dict[str, Any]] = []
    for it in sale_items:
        med = getattr(it, "medicine", None)
        item_type, item_code, problem = _item_identity(med, it.medicine_id, cfg.rin)
        if problem and problem not in problems:
            problems.append(problem)
        qty = D(it.quantity)
        if qty <= ZERO:
            problems.append(f"invalid quantity on item {it.id}")
            continue
        pre_net = money_round(D(it.line_total))
        pre_nets.append(pre_net)
        partial.append(
            {
                "internal_code": str(it.medicine_id),
                "description": (it.medicine_name_ar or it.medicine_name_en or "").strip() or "Medicine",
                "item_type": item_type,
                "item_code": item_code,
                "unit_type": codes.unit_type_code(it.unit),
                "quantity": qty,
                "unit_price": D(it.unit_price),
                "pre_net": pre_net,
                # the treatment this line was sold under; None on a line sold before per-line VAT
                "rate": D(it.tax_rate_pct) if getattr(it, "tax_rate_pct", None) is not None else None,
                "treatment": getattr(it, "tax_treatment", None),
                "reason": getattr(it, "tax_reason_code", None),
                "stored_tax": D(it.tax_amount) if getattr(it, "tax_amount", None) is not None else None,
            }
        )
    if problems:
        raise ReceiptBuildError(problems)

    # `Sale.discount_amount` is the invoice-level discount only: each line's own discount is already off its
    # `line_total`, so this is exactly the figure left to spread (#2088)
    invoice_discount = money_round(D(sale.discount_amount))
    tax_amount = money_round(D(sale.tax_amount))
    discount_parts = allocate_money(invoice_discount, pre_nets)
    nets = [p["pre_net"] - d for p, d in zip(partial, discount_parts)]
    if partial and all(p["stored_tax"] is not None for p in partial):
        # every line carries the tax it was charged: use them, and refuse to issue a document whose lines do not add
        # up to the sale's own figure rather than quietly re-deriving one
        tax_parts = [money_round(p["stored_tax"]) for p in partial]
        if sum(tax_parts, ZERO) != tax_amount:
            raise ReceiptBuildError([f"line VAT adds up to {sum(tax_parts, ZERO)} but the sale's tax is {tax_amount}"])
    else:
        tax_parts = allocate_money(tax_amount, nets)
    taxable = sum(nets, ZERO)
    rate = (tax_amount * Decimal(100) / taxable).quantize(Decimal("0.01")) if tax_amount > ZERO and taxable > ZERO else ZERO

    lines = []
    for p, n, t in zip(partial, nets, tax_parts):
        extra = {k: p[k] for k in ("rate", "treatment", "reason")}
        body = {k: v for k, v in p.items() if k not in ("rate", "treatment", "reason", "stored_tax")}
        lines.append(LineBase(net=n, tax=t, **body, **extra))
    total_dec = money_round(D(sale.total_amount))
    computed_total = sum((n + t for n, t in zip(nets, tax_parts)), ZERO)
    # The lines must tie to the sale's own total to the piastre. This used to allow a five-piastre band, so a line
    # whose tax came out negative (and whose tax item was then dropped) could disagree with the header by 0.04 and
    # still be sent to ETA (#1686). Rounding rule: each line's net and tax are already money_round'ed, so the sum of
    # rounded line values is the figure the document states.
    if money_round(computed_total) != money_round(total_dec):
        raise ReceiptBuildError([f"lines add up to {computed_total} but the sale total is {total_dec}"])
    if total_dec >= codes.BUYER_ID_REQUIRED_FROM_EGP:
        raise ReceiptBuildError(["buyer national ID is required from EGP 150000 and the sale has no buyer ID field"])

    issued_at = sale.created_at or clock.now()
    name, phone = _buyer_from_sale(sale)
    doc = _assemble(
        cfg=cfg,
        lines=lines,
        rate=rate,
        issued_at=issued_at,
        receipt_number=sale.invoice_number,
        previous_uuid=previous_uuid,
        receipt_type=cfg.sale_receipt_type,
        payment_method=codes.payment_method_code(sale.payment_method),
        delivery_mode=codes.DELIVERY_MODE_OWN_DRIVER if (sale.order_type or "") == "delivery" else codes.DELIVERY_MODE_COUNTER,
        buyer_name=name,
        buyer_phone=phone,
        reference_old_uuid=reference_old_uuid,
    )
    return _finish(doc, _seller_name(settings))


def build_return_receipt(
    sale_return: Any,
    sale: Any,
    cfg: EtaConfig,
    settings: dict[str, str],
    previous_uuid: str,
    reference_uuid: str,
    reference_old_uuid: str = "",
    return_items: Optional[Iterable[Any]] = None,
    receipt_number: str = "",
) -> dict[str, Any]:
    """Return receipt for a partial or full return. `reference_uuid` is the UUID of the sale receipt.

    Each returned line carries the amount the customer got back (tax included); the tax share is taken
    out using the sale's effective VAT rate.
    """
    problems: list[str] = []
    _check_common(cfg, settings, problems)
    if not reference_uuid:
        problems.append("the original sale has no ETA receipt to reference")
    rows = list(return_items if return_items is not None else sale_return.items or [])
    if not rows:
        problems.append("return has no items")

    # the subtotal is the gross of the lines: take the invoice discount and the lines' own discounts off it
    line_discounts = sum((D(getattr(it, "discount_amount", 0) or 0) for it in (sale.items or [])), ZERO)
    taxable = money_round(D(sale.subtotal) - D(sale.discount_amount) - line_discounts)
    tax_amount = money_round(D(sale.tax_amount))
    rate = (tax_amount * Decimal(100) / taxable).quantize(Decimal("0.01")) if tax_amount > ZERO and taxable > ZERO else ZERO

    lines: list[LineBase] = []
    for r in rows:
        med = getattr(r, "medicine", None)
        item_type, item_code, problem = _item_identity(med, r.medicine_id, cfg.rin)
        if problem and problem not in problems:
            problems.append(problem)
        qty = D(r.quantity)
        gross = money_round(D(r.amount))
        if qty <= ZERO:
            problems.append(f"invalid quantity on return item {r.id}")
            continue
        net = money_round(gross * Decimal(100) / (Decimal(100) + rate)) if rate > ZERO else gross
        tax = gross - net
        sale_item = getattr(r, "sale_item", None)
        name = ""
        if sale_item is not None:
            name = (sale_item.medicine_name_ar or sale_item.medicine_name_en or "").strip()
        if not name and med is not None:
            name = (med.name_ar or med.name_en or "").strip()
        lines.append(
            LineBase(
                internal_code=str(r.medicine_id),
                description=name or "Medicine",
                item_type=item_type,
                item_code=item_code,
                unit_type=codes.unit_type_code(r.unit),
                quantity=qty,
                unit_price=D(r.unit_price),
                pre_net=net,
                net=net,
                tax=tax,
            )
        )
    if problems:
        raise ReceiptBuildError(problems)

    name, phone = _buyer_from_sale(sale)
    doc = _assemble(
        cfg=cfg,
        lines=lines,
        rate=rate,
        issued_at=sale_return.created_at or clock.now(),
        receipt_number=receipt_number or f"RET-{sale_return.id}",
        previous_uuid=previous_uuid,
        receipt_type=cfg.return_receipt_type,
        payment_method=codes.payment_method_code(sale_return.refund_method),
        delivery_mode=codes.DELIVERY_MODE_COUNTER,
        buyer_name=name,
        buyer_phone=phone,
        reference_uuid=reference_uuid,
        reference_old_uuid=reference_old_uuid,
    )
    return _finish(doc, _seller_name(settings))
