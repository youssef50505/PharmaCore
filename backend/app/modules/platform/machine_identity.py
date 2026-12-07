"""Which machine a license is bound to: the error a bad code raises, the salt, and the 16-character fingerprint derived from the most stable id the OS offers."""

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


FINGERPRINT_SALT = b"pharmacore-license-v1"


class LicenseError(ValueError):
    """The license file cannot be used. The message is safe to show to the owner."""


# ---------------------------------------------------------------- canonical encoding and signatures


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


