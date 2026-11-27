"""Canonical serialization, receipt UUID and batch hash for the ETA e-receipt API.

ETA algorithm: https://sdk.invoicing.eta.gov.eg/document-serialization-approach/
UUID steps:    https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/ ("How to generate receipt UUID?")

Numbers are kept exactly as they are written in the JSON that is sent ("0.0" must stay "0.0"), so
the same text is used to build the wire JSON and the hash input. Amounts are Decimal in the
receipt dict and are rendered by `format_number`.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

_FIVE_PLACES = Decimal("0.00001")


class RawNumber(str):
    """A JSON number kept as its original text (used when re-reading stored wire JSON)."""


def format_number(value: Decimal | int | float | str) -> str:
    """Shortest exact text for a number with at most 5 decimals, always with a decimal point."""
    d = value if isinstance(value, Decimal) else Decimal(str(value))
    d = d.quantize(_FIVE_PLACES)
    text = format(d, "f").rstrip("0")
    if text.endswith("."):
        text += "0"
    if text.startswith("."):
        text = "0" + text
    if text in ("-0.0",):
        text = "0.0"
    return text


def _scalar_text(value: Any) -> str:
    if isinstance(value, RawNumber):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (Decimal, int, float)):
        return format_number(value)
    return str(value)


def serialize(node: Any) -> str:
    """ETA canonical text of a receipt (or of a `{"receipts": [...]}` batch)."""
    if not isinstance(node, dict):
        return '"' + _scalar_text(node) + '"'
    out: list[str] = []
    for name, value in node.items():
        if value is None:
            continue
        upper = '"' + name.upper() + '"'
        if isinstance(value, list):
            out.append(upper)
            for item in value:
                out.append(upper)
                out.append(serialize(item))
        else:
            out.append(upper)
            out.append(serialize(value))
    return "".join(out)


def receipt_uuid(receipt: dict[str, Any]) -> str:
    """SHA-256 hex of the canonical receipt with an empty header.uuid."""
    header = dict(receipt["header"])
    header["uuid"] = ""
    probe = dict(receipt)
    probe["header"] = header
    return hashlib.sha256(serialize(probe).encode("utf-8")).hexdigest()


def batch_hash(receipts: list[dict[str, Any]]) -> bytes:
    """32-byte SHA-256 of the canonical batch (all receipts, signatures excluded). This is what gets signed."""
    return hashlib.sha256(serialize({"receipts": receipts}).encode("utf-8")).digest()


def to_wire_json(node: Any) -> str:
    """Compact JSON text. Decimal values are written with `format_number`, everything else as plain JSON."""
    if isinstance(node, dict):
        return "{" + ",".join(
            json.dumps(k, ensure_ascii=False) + ":" + to_wire_json(v) for k, v in node.items() if v is not None
        ) + "}"
    if isinstance(node, list):
        return "[" + ",".join(to_wire_json(v) for v in node) + "]"
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, RawNumber):
        return str(node)
    if isinstance(node, (Decimal, int, float)):
        return format_number(node)
    return json.dumps(node, ensure_ascii=False)


def from_wire_json(text: str) -> dict[str, Any]:
    """Parse stored wire JSON without touching the number text."""
    return json.loads(text, parse_float=RawNumber, parse_int=RawNumber)
