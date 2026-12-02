"""Offline license check: a signed license file, verified with a public key, no network.

Why this shape (local-first, see docs/licensing.md):
  * the pharmacy PC never calls home: the owner issues a small JSON file, the app verifies it locally;
  * Ed25519 signature over the canonical payload, so a customer cannot edit the expiry or the machine;
  * the license is bound to one machine through a fingerprint the owner reads off the activation screen;
  * the signing (private) key never ships: only the public key is compiled in.

This module is pure (no database, no web framework). Enforcement lives elsewhere and is OFF by default.
The code is GPL: this is a convenience and an honest-customer check, not copy protection.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

PRODUCT = "pharmacore"
FORMAT_VERSION = 1
FINGERPRINT_SALT = b"pharmacore-license-v1"
EXPIRY_WARNING_DAYS = 30
DEFAULT_GRACE_DAYS = 14

# Every state the app can be in. WRITABLE_STATES keep working; every other state is read-only in enforce mode.
STATE_OFF = "off"                    # licensing disabled (default): nothing is checked
STATE_UNLICENSED = "unlicensed"      # enforcement on, no license file yet
STATE_VALID = "valid"
STATE_EXPIRING = "expiring"          # valid, but ends within EXPIRY_WARNING_DAYS: show a warning
STATE_GRACE = "grace"                # expired, inside the grace window: full function plus a loud warning
STATE_EXPIRED = "expired"            # past the grace window
STATE_INVALID = "invalid"            # unreadable, wrong product or bad signature
STATE_WRONG_MACHINE = "wrong_machine"
WRITABLE_STATES = frozenset({STATE_OFF, STATE_VALID, STATE_EXPIRING, STATE_GRACE})

MODE_OFF = "off"
MODE_ENFORCE = "enforce"


class LicenseError(ValueError):
    """The license file cannot be used. The message is safe to show to the owner."""


# ---------------------------------------------------------------- canonical encoding and signatures

def canonical_bytes(payload: dict[str, Any]) -> bytes:
    """Stable bytes for signing: sorted keys, no spaces, ASCII escapes. Signer and verifier share this."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except Exception as exc:
        raise LicenseError("The license file is damaged (bad encoding).") from exc


def public_key_from_b64(text: str) -> Ed25519PublicKey:
    raw = _b64d(text.strip())
    if len(raw) != 32:
        raise LicenseError("The public key must be 32 bytes (base64url).")
    return Ed25519PublicKey.from_public_bytes(raw)


def sign_license(payload: dict[str, Any], private_key: Ed25519PrivateKey) -> dict[str, Any]:
    """Returns the license document {"payload": ..., "signature": ...}. Used by the owner's tool and tests."""
    return {"payload": payload, "signature": _b64e(private_key.sign(canonical_bytes(payload)))}


def build_payload(*, license_id: str, customer: str, machine_id: str | None, expires_at: date | None,
                  issued_at: date, notes: str = "") -> dict[str, Any]:
    """machine_id None means "any machine" (use sparingly); expires_at None means perpetual."""
    return {
        "product": PRODUCT,
        "v": FORMAT_VERSION,
        "license_id": license_id,
        "customer": customer,
        "machine_id": normalize_machine_id(machine_id) if machine_id else "*",
        "issued_at": issued_at.isoformat(),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "notes": notes,
    }


# ---------------------------------------------------------------- machine fingerprint

_FINGERPRINT_RE = re.compile(r"^[0-9A-F]{16}$")


def normalize_machine_id(text: str) -> str:
    """Accepts 'ABCD-EFGH-...' in any case, with or without dashes/spaces. Raises on garbage."""
    cleaned = re.sub(r"[\s-]", "", text or "").upper()
    if not _FINGERPRINT_RE.match(cleaned):
        raise LicenseError("The machine code must be 16 letters/digits (0-9, A-F), like 1A2B-3C4D-5E6F-7A8B.")
    return "-".join(cleaned[i:i + 4] for i in range(0, 16, 4))


def _raw_machine_identity() -> str:
    """The most stable id the OS offers. Falls back to the network card address (less stable, still local)."""
    try:
        if sys.platform.startswith("win"):
            import winreg  # type: ignore[import-not-found]
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                return str(winreg.QueryValueEx(key, "MachineGuid")[0])
        if sys.platform == "darwin":
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                                 text=True, timeout=5).stdout
            m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
            if m:
                return m.group(1)
        else:
            for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                try:
                    text = Path(p).read_text(encoding="ascii").strip()
                except OSError:
                    continue
                if text:
                    return text
    except Exception:  # an unreadable registry or missing tool must never crash the app
        pass
    return f"mac:{uuid.getnode():012x}:{platform.system()}"


def machine_fingerprint(raw_identity: str | None = None) -> str:
    """16 hex characters (grouped by 4) derived from the machine identity. One-way: the raw id is not exposed."""
    raw = raw_identity if raw_identity is not None else os.getenv("PHARMACORE_LICENSE_MACHINE_ID_OVERRIDE") or _raw_machine_identity()
    digest = hashlib.sha256(FINGERPRINT_SALT + raw.strip().lower().encode("utf-8")).hexdigest().upper()
    return normalize_machine_id(digest[:16])


# ---------------------------------------------------------------- evaluation

@dataclass(frozen=True)
class LicenseStatus:
    state: str
    mode: str = MODE_ENFORCE
    machine_id: str = ""
    customer: str = ""
    license_id: str = ""
    expires_at: str | None = None
    days_left: int | None = None        # negative once expired
    grace_days: int = DEFAULT_GRACE_DAYS
    grace_ends_at: str | None = None
    message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def writable(self) -> bool:
        return self.state in WRITABLE_STATES

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state, "mode": self.mode, "writable": self.writable, "machine_id": self.machine_id,
            "customer": self.customer, "license_id": self.license_id, "expires_at": self.expires_at,
            "days_left": self.days_left, "grace_days": self.grace_days, "grace_ends_at": self.grace_ends_at,
            "message": self.message,
        }


def verify_document(doc: Any, public_key: Ed25519PublicKey) -> dict[str, Any]:
    """Checks structure, product and signature. Returns the payload or raises LicenseError."""
    if not isinstance(doc, dict) or not isinstance(doc.get("payload"), dict) or not isinstance(doc.get("signature"), str):
        raise LicenseError("This is not a PharmaCore license file.")
    payload = doc["payload"]
    try:
        public_key.verify(_b64d(doc["signature"]), canonical_bytes(payload))
    except InvalidSignature:
        raise LicenseError("The license signature is not valid. The file was changed or was not issued by the vendor.") from None
    if payload.get("product") != PRODUCT or payload.get("v") != FORMAT_VERSION:
        raise LicenseError("This license is for a different product or an unsupported format version.")
    for key in ("license_id", "customer", "machine_id", "issued_at"):
        if not isinstance(payload.get(key), str) or not payload[key]:
            raise LicenseError(f"The license is missing '{key}'.")
    exp = payload.get("expires_at")
    if exp is not None:
        try:
            date.fromisoformat(exp)
        except (TypeError, ValueError):
            raise LicenseError("The license expiry date is not valid.") from None
    return payload


def evaluate(doc: Any, public_key: Ed25519PublicKey | None, today: date, machine_id: str,
             grace_days: int = DEFAULT_GRACE_DAYS) -> LicenseStatus:
    """The single decision function. `doc` None means no license file. No I/O, so it is easy to test."""
    base = {"machine_id": machine_id, "grace_days": grace_days}
    if doc is None:
        return LicenseStatus(STATE_UNLICENSED, message="No license is installed. Activate with a license file.", **base)
    if public_key is None:
        return LicenseStatus(STATE_INVALID, message="This build has no license public key, so no license can be verified.", **base)
    try:
        payload = verify_document(doc, public_key)
    except LicenseError as exc:
        return LicenseStatus(STATE_INVALID, message=str(exc), **base)
    ident = {"customer": payload["customer"], "license_id": payload["license_id"], **base}
    bound = payload["machine_id"]
    if bound != "*" and bound != machine_id:
        return LicenseStatus(STATE_WRONG_MACHINE, expires_at=payload.get("expires_at"),
                             message="This license was issued for a different computer.", **ident)
    exp = payload.get("expires_at")
    if exp is None:
        return LicenseStatus(STATE_VALID, message="Perpetual license.", **ident)
    exp_date = date.fromisoformat(exp)
    days_left = (exp_date - today).days
    grace_end = date.fromordinal(exp_date.toordinal() + grace_days)
    common = {"expires_at": exp, "days_left": days_left, "grace_ends_at": grace_end.isoformat(), **ident}
    if days_left >= 0:
        if days_left <= EXPIRY_WARNING_DAYS:
            return LicenseStatus(STATE_EXPIRING, message=f"The license ends in {days_left} day(s). Renew it soon.", **common)
        return LicenseStatus(STATE_VALID, message="License is valid.", **common)
    if today <= grace_end:
        return LicenseStatus(STATE_GRACE, message=(
            f"The license expired on {exp}. Everything still works until {grace_end.isoformat()}, "
            "then the app becomes read-only. Renew now."), **common)
    return LicenseStatus(STATE_EXPIRED, message=(
        f"The license expired on {exp}. The app is read-only: you can view data, print, back up and export, "
        "but not record changes. Install a renewed license to continue."), **common)


# ---------------------------------------------------------------- clock rollback guard

def effective_today(real_today: date, high_water_file: Path) -> date:
    """Never goes backwards: remembers the latest date seen so setting the PC clock back does not extend a license.
    A failure to read or write the marker is ignored (the real date is used)."""
    latest = real_today
    try:
        seen = date.fromisoformat(high_water_file.read_text(encoding="ascii").strip())
        if seen > latest:
            latest = seen
    except (OSError, ValueError):
        pass
    if latest == real_today:
        try:
            high_water_file.write_text(real_today.isoformat(), encoding="ascii")
        except OSError:
            pass
    return latest


# ---------------------------------------------------------------- files

def parse_license_text(text: str) -> dict[str, Any]:
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        raise LicenseError("This is not a PharmaCore license file (not valid JSON).") from None
    if not isinstance(doc, dict):
        raise LicenseError("This is not a PharmaCore license file.")
    return doc


def read_license_file(path: Path) -> dict[str, Any] | None:
    """None when there is no file. A damaged file raises LicenseError so the app can say so."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return parse_license_text(text)


def write_license_file(path: Path, doc: dict[str, Any]) -> None:
    """Atomic: a power cut mid-write never leaves a half license that would lock the pharmacy out."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, path)

