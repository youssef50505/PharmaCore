"""Signing integration point for ETA receipt batches.

ETA step list (https://sdk.invoicing.eta.gov.eg/receipt-batch-signature-creation/): canonicalize the batch,
SHA-256 it, sign the hash with CAdES-BES using the taxpayer's e-seal certificate, Base64 the signature and
put it in `signatures` as `{"signatureType": "I", "value": "..."}`.

The private key stays outside this app (USB token, HSM, or ETA's toolkit signer). The app only knows a
command to call. `PHARMACORE_ETA_SIGNER_COMMAND` is split like a shell line but run WITHOUT a shell. The
hash is written to its stdin as 64 hex characters and the Base64 CAdES-BES signature is read from stdout.
Exit code 0 means success. Anything else is an error and the batch stays queued.

ETA states that signature validation is not enabled yet, but the submit page says at least the issuer
signature must be present. With no signer configured, `signatures` is left out. Test this in the ETA
pre-production sandbox before go-live.
"""
from __future__ import annotations

import base64
import binascii
import os
import shlex
import subprocess
from typing import Protocol


class SigningError(RuntimeError):
    pass


class Signer(Protocol):
    def sign(self, digest: bytes) -> str:
        """Return the Base64 CAdES-BES signature of the 32-byte digest."""


class ExternalCommandSigner:
    def __init__(self, command: str, timeout_seconds: float = 30.0):
        is_posix = os.name != "nt"
        parts = shlex.split(command, posix=is_posix)
        if not is_posix:
            parts = [
                p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p
                for p in parts
            ]
        self.argv = parts
        if not self.argv:
            raise SigningError("signer command is empty")
        self.timeout = timeout_seconds

    def sign(self, digest: bytes) -> str:
        try:
            done = subprocess.run(  # noqa: S603 (argv list, no shell)
                self.argv,
                input=digest.hex() + "\n",
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SigningError(f"signer did not run: {type(exc).__name__}") from exc
        if done.returncode != 0:
            raise SigningError(f"signer exited with code {done.returncode}")
        value = done.stdout.strip()
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SigningError("signer output is not Base64") from exc
        if len(raw) < 64:
            raise SigningError("signer output is too short to be a CAdES-BES signature")
        return value


def signer_from_command(command: str) -> Signer | None:
    """None when no command is configured (batches go out unsigned)."""
    return ExternalCommandSigner(command) if command.strip() else None
