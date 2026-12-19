"""Local copy of the ETA "main calculations" checks (all tolerate +/-0.5 like ETA does).

https://sdk.invoicing.eta.gov.eg/main-calculations/ and the core field rules in
https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/. A receipt that fails here would invalidate the whole
batch at ETA, so the queue refuses to send it.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from decimal import Decimal
from app.modules.finance import einvoice_codes as codes

TOL = Decimal("0.5")  # ETA's own tolerance on the derived amounts (the SDK documents +/-0.5)
PI = Decimal("0.01")  # money conservation is not a band: a document has to tie to the piastre
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _d(v: Any) -> Decimal:
    return Decimal(str(v))


def _sum(values) -> Decimal:
    return sum((_d(v) for v in values), Decimal("0"))


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= TOL


def _header_and_seller_problems(header: dict, seller: dict, now: datetime) -> list[str]:
    """The seller identity, the branch address, and the receipt header fields ETA refuses a batch for."""
    errors: list[str] = []
    if not re.fullmatch(r"\d{9}", str(seller.get("rin", ""))):
        errors.append("seller.rin must be 9 digits")
    for key in ("companyTradeName", "branchCode", "deviceSerialNumber", "activityCode"):
        if not seller.get(key):
            errors.append(f"seller.{key} is required")
    for key in ("governate", "regionCity", "street", "buildingNumber"):
        if not seller.get("branchAddress", {}).get(key):
            errors.append(f"seller.branchAddress.{key} is required")
    if not _HEX64.fullmatch(str(header.get("uuid", ""))):
        errors.append("header.uuid must be 64 hex characters")
    prev = str(header.get("previousUUID", ""))
    if prev and not _HEX64.fullmatch(prev):
        errors.append("header.previousUUID must be empty or 64 hex characters")
    if not header.get("receiptNumber"):
        errors.append("header.receiptNumber is required")
    try:
        issued = datetime.strptime(header.get("dateTimeIssued", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if issued > now:
            errors.append("header.dateTimeIssued is in the future")
    except ValueError:
        errors.append("header.dateTimeIssued must look like 2026-01-31T10:00:00Z")
    return errors


def _document_problems(doc: dict[str, Any], buyer: dict, items: list) -> list[str]:
    """Document type, payment method, the buyer's id shape, and whether there are lines to send at all."""
    errors: list[str] = []
    if doc.get("documentType", {}).get("typeVersion") != codes.TYPE_VERSION:
        errors.append("documentType.typeVersion must be 1.2")
    if doc.get("paymentMethod") not in codes.PAYMENT_METHOD_CODES:
        errors.append("paymentMethod is not an ETA payment method code")
    if buyer.get("type") == codes.BUYER_TYPE_BUSINESS and not re.fullmatch(r"\d{9}", str(buyer.get("id", ""))):
        errors.append("buyer.id must be 9 digits for a business buyer")
    if buyer.get("type") == codes.BUYER_TYPE_PERSON and buyer.get("id") and not re.fullmatch(r"\d{14}", str(buyer["id"])):
        errors.append("buyer.id must be 14 digits for a person")
    if not items:
        errors.append("itemData is empty")
    if len(items) > codes.MAX_LINES_PER_RECEIPT:
        errors.append("too many lines")
    return errors


def _item_problems(items: list) -> list[str]:
    """Each line: quantity, price, code and type, the line's own totals, and its VAT arithmetic."""
    errors: list[str] = []
    for n, it in enumerate(items, 1):
        tag = f"itemData[{n}]"
        qty, price = _d(it.get("quantity", 0)), _d(it.get("unitPrice", 0))
        if qty <= 0:
            errors.append(f"{tag}.quantity must be above 0")
        if price < 0:
            errors.append(f"{tag}.unitPrice must not be negative")
        if not it.get("itemCode") or it.get("itemType") not in ("GS1", "EGS"):
            errors.append(f"{tag} needs itemType GS1 or EGS and an itemCode")
        total_sale = _d(it.get("totalSale", 0))
        if not _close(total_sale, qty * price):
            errors.append(f"{tag}.totalSale must equal quantity x unitPrice")
        commercial = _sum(a["amount"] for a in it.get("commercialDiscountData", []))
        addl = _d(it.get("additionalCommercialDiscount", {}).get("amount", 0))
        if not _close(_d(it.get("netSale", 0)), total_sale - commercial - addl):
            errors.append(f"{tag}.netSale must equal totalSale minus discounts")
        taxes = it.get("taxableItems", [])
        types = [t["taxType"] for t in taxes]
        if len(types) != len(set(types)):
            errors.append(f"{tag} repeats a tax type")
        expected_total = _d(it.get("netSale", 0)) + _sum(t["amount"] for t in taxes)
        if not _close(_d(it.get("total", 0)), expected_total):
            errors.append(f"{tag}.total must equal netSale plus taxes")
        # A line is never discounted by a negative amount: a net sale above the price it was sold at is a figure the
        # shop cannot explain to the authority or to its own books (#1686).
        net = _d(it.get("netSale", 0))
        if net > total_sale + PI:
            errors.append(f"{tag}.netSale {net} is above its own totalSale {total_sale}: a line cannot be discounted "
                          "by a negative amount")
        if addl < 0:
            errors.append(f"{tag}.additionalCommercialDiscount must not be negative")
        for a in it.get("commercialDiscountData", []):
            if _d(a.get("amount", 0)) < 0:
                errors.append(f"{tag}.commercialDiscountData must not carry a negative amount")
        # A zero-tax line (an exempt medicine, a delivery fee) carries no taxableItems entry, and that is legal; what
        # is not legal is charging tax with no tax item behind it.
        if not taxes and _d(it.get("total", 0)) > _d(it.get("netSale", 0)) + PI:
            errors.append(f"{tag} charges tax with no taxableItems entry")
        for t in taxes:
            if _d(t.get("amount", 0)) < 0:
                errors.append(f"{tag} carries a negative tax amount")
            if t["taxType"] == "T1" and _d(t.get("rate", 0)) > 0:
                if not _close(_d(t["amount"]), _d(it["netSale"]) * _d(t["rate"]) / 100):
                    errors.append(f"{tag} VAT amount does not match rate x netSale")
    return errors


def _totals_problems(doc: dict[str, Any], items: list) -> list[str]:
    """The document totals against the lines they are supposed to add up from."""
    errors: list[str] = []
    if not _close(_d(doc.get("totalSales", 0)), _sum(i.get("totalSale", 0) for i in items)):
        errors.append("totalSales must equal the sum of line totalSale")
    if not _close(_d(doc.get("netAmount", 0)), _sum(i.get("netSale", 0) for i in items)):
        errors.append("netAmount must equal the sum of line netSale")
    if not _close(_d(doc.get("totalAmount", 0)), _sum(i.get("total", 0) for i in items)):
        errors.append("totalAmount must equal the sum of line total")
    tax_sum = _sum(t["amount"] for i in items for t in i.get("taxableItems", []))
    tax_totals = _sum(t["amount"] for t in doc.get("taxTotals", []))
    if not _close(tax_totals, tax_sum):
        errors.append("taxTotals must equal the sum of line taxes")
    # The document ties to the piastre, not to a band: netSale + tax has to equal totalAmount exactly, and the tax
    # totals have to be the lines' own tax. A 0.04 disagreement used to pass under a five-piastre tolerance (#1686).
    line_net = _sum(i.get("netSale", 0) for i in items)
    if _d(doc.get("totalAmount", 0)).quantize(PI) != (line_net + tax_sum).quantize(PI):
        errors.append("totalAmount must equal the sum of line netSale plus line tax, to the piastre")
    if tax_totals.quantize(PI) != tax_sum.quantize(PI):
        errors.append("taxTotals must equal the sum of line taxes, to the piastre")
    if _d(doc.get("totalCommercialDiscount", 0)) > _d(doc.get("totalSales", 0)) + TOL:
        errors.append("totalCommercialDiscount cannot exceed totalSales")
    commercial_sum = _sum(a["amount"] for i in items for a in i.get("commercialDiscountData", [])) + _sum(
        i.get("additionalCommercialDiscount", {}).get("amount", 0) for i in items)
    if not _close(_d(doc.get("totalCommercialDiscount", 0)), commercial_sum):
        errors.append("totalCommercialDiscount must equal the sum of line commercial discounts")
    return errors


def validate_receipt(doc: dict[str, Any], now_utc: datetime | None = None) -> list[str]:
    """Return a list of problems; empty means the receipt passes the local checks."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    header = doc.get("header", {})
    seller = doc.get("seller", {})
    buyer = doc.get("buyer", {})
    items = doc.get("itemData") or []

    errors: list[str] = []
    errors += _header_and_seller_problems(header, seller, now)
    errors += _document_problems(doc, buyer, items)
    errors += _item_problems(items)
    errors += _totals_problems(doc, items)
    return errors
