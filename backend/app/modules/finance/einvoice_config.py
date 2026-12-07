"""ETA e-receipt configuration.

Secrets (client secret, POS pre-shared key) come only from environment variables. The settings table is
copied into backups and its changes are written to the audit trail, so it must never hold them.
Non-secret values (tax number, branch address, POS serial, activity code) live in system settings.

Environment variables (see docs/compliance/eta-ereceipt.md):
  PHARMACORE_ETA_ENV             preprod (default) or prod
  PHARMACORE_ETA_CLIENT_ID       POS client id issued by ETA
  PHARMACORE_ETA_CLIENT_SECRET   POS client secret issued by ETA
  PHARMACORE_ETA_PRESHARED_KEY   POS pre-shared key issued by ETA
  PHARMACORE_ETA_OS_VERSION      reported as header pososversion (default "windows")
  PHARMACORE_ETA_MODEL_FRAMEWORK reported as header posmodelframework (default "1")
  PHARMACORE_ETA_SIGNER_COMMAND  command that signs a hash (see einvoice_signing.py); empty = unsigned
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from app.modules.finance import einvoice_codes as codes

ENVIRONMENTS = {
    "preprod": {
        "identity": "https://id.preprod.eta.gov.eg",
        "api": "https://api.preprod.invoicing.eta.gov.eg",
        "portal": "https://preprod.invoicing.eta.gov.eg",
    },
    "prod": {
        "identity": "https://id.eta.gov.eg",
        "api": "https://api.invoicing.eta.gov.eg",
        "portal": "https://invoicing.eta.gov.eg",
    },
}

DEFAULT_ACTIVITY_CODE = "4772"  # retail sale of pharmaceutical goods; confirm against the ETA profile


def digits_only(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


@dataclass(frozen=True)
class EtaConfig:
    enabled: bool
    environment: str
    rin: str
    activity_code: str
    pos_serial: str
    branch_code: str
    governorate: str
    region_city: str
    street: str
    building_number: str
    postal_code: str
    sale_receipt_type: str
    return_receipt_type: str
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    preshared_key: str = field(default="", repr=False)
    os_version: str = "windows"
    model_framework: str = "1"
    signer_command: str = ""

    @property
    def urls(self) -> dict[str, str]:
        return ENVIRONMENTS[self.environment]

    def missing_for_building(self) -> list[str]:
        """Settings the receipt itself needs (no credentials)."""
        missing = []
        if len(self.rin) != 9:
            missing.append("tax_number (9-digit ETA registration number)")
        for key, value in (
            ("eta_pos_serial", self.pos_serial),
            ("eta_branch_code", self.branch_code),
            ("eta_branch_governorate", self.governorate),
            ("eta_branch_region_city", self.region_city),
            ("eta_branch_street", self.street),
            ("eta_branch_building", self.building_number),
        ):
            if not value:
                missing.append(key)
        return missing

    def missing_for_submission(self) -> list[str]:
        """Everything needed to send: receipt settings plus ETA credentials."""
        missing = self.missing_for_building()
        for name, value in (
            ("PHARMACORE_ETA_CLIENT_ID", self.client_id),
            ("PHARMACORE_ETA_CLIENT_SECRET", self.client_secret),
            ("PHARMACORE_ETA_PRESHARED_KEY", self.preshared_key),
        ):
            if not value:
                missing.append(name)
        return missing


# The ETA keys that can be set per branch: `_setting` reads `{key}_{branch_id}` before the shared value, so a
# pharmacy with two branches can send each one's identity. This tuple is the single source - the settings whitelist
# generates the per-branch shape from it instead of listing it again by hand (a hand-written copy is what let
# branch 2 send branch 1's identity, issue 2110).
BRANCH_KEYS = (
    "eta_pos_serial",
    "eta_branch_code",
    "eta_branch_governorate",
    "eta_branch_region_city",
    "eta_branch_street",
    "eta_branch_building",
    "eta_branch_postal_code",
)


# The branch the unsuffixed ETA keys belong to. They were entered before a second branch existed, so they are the
# first branch's identity; a shop whose first branch is not id 1 names it with `eta_primary_branch_id`.
DEFAULT_PRIMARY_BRANCH_ID = 1


def primary_branch_id(settings: Mapping[str, str]) -> int:
    raw = (settings.get("eta_primary_branch_id") or "").strip()
    return int(raw) if raw.isdigit() else DEFAULT_PRIMARY_BRANCH_ID


def _setting(
    settings: Mapping[str, str],
    key: str,
    branch_id: int | None = None,
    default: str = "",
    primary_branch: int | None = None,
) -> str:
    if branch_id is not None:
        override = (settings.get(f"{key}_{branch_id}") or "").strip()
        if override:
            return override
        # Absence of an identity is not another branch's identity (#2025): the unsuffixed keys belong to the
        # primary branch only, so any other branch without its own keys resolves to nothing and the receipt
        # refuses instead of borrowing branch 1's code, address and serial.
        if primary_branch is not None and int(branch_id) != primary_branch:
            return ""
    return (settings.get(key) or default).strip()


def load_config(
    settings: Mapping[str, str],
    branch: Any = None,
    env: Mapping[str, str] | None = None,
    primary_branch: int | None = None,
) -> EtaConfig:
    """Build the config for one branch. `branch` only needs `.id`, `.address`."""
    env = os.environ if env is None else env
    branch_id = getattr(branch, "id", None)
    if primary_branch is None:
        primary_branch = primary_branch_id(settings)
    environment = (env.get("PHARMACORE_ETA_ENV") or "preprod").strip().lower()
    if environment not in ENVIRONMENTS:
        raise ValueError("PHARMACORE_ETA_ENV must be 'preprod' or 'prod'.")
    rin = digits_only(settings.get("eta_rin") or settings.get("tax_number"))
    street = _setting(settings, "eta_branch_street", branch_id, primary_branch=primary_branch) or (getattr(branch, "address", "") or "").strip()
    return EtaConfig(
        enabled=(settings.get("eta_enabled") or "").strip().lower() in ("1", "true", "yes"),
        environment=environment,
        rin=rin,
        activity_code=_setting(settings, "eta_activity_code", default=DEFAULT_ACTIVITY_CODE),
        pos_serial=_setting(settings, "eta_pos_serial", branch_id, primary_branch=primary_branch),
        branch_code=_setting(settings, "eta_branch_code", branch_id, primary_branch=primary_branch),
        governorate=_setting(settings, "eta_branch_governorate", branch_id, primary_branch=primary_branch),
        region_city=_setting(settings, "eta_branch_region_city", branch_id, primary_branch=primary_branch),
        street=street,
        building_number=_setting(settings, "eta_branch_building", branch_id, primary_branch=primary_branch),
        postal_code=_setting(settings, "eta_branch_postal_code", branch_id, primary_branch=primary_branch),
        sale_receipt_type=_setting(settings, "eta_sale_receipt_type", default=codes.RECEIPT_TYPE_SALE),
        return_receipt_type=_setting(settings, "eta_return_receipt_type", default=codes.RECEIPT_TYPE_RETURN),
        client_id=(env.get("PHARMACORE_ETA_CLIENT_ID") or "").strip(),
        client_secret=(env.get("PHARMACORE_ETA_CLIENT_SECRET") or "").strip(),
        preshared_key=(env.get("PHARMACORE_ETA_PRESHARED_KEY") or "").strip(),
        os_version=(env.get("PHARMACORE_ETA_OS_VERSION") or "windows").strip(),
        model_framework=(env.get("PHARMACORE_ETA_MODEL_FRAMEWORK") or "1").strip(),
        signer_command=(env.get("PHARMACORE_ETA_SIGNER_COMMAND") or "").strip(),
    )


def branch_identity(settings: Mapping[str, str], branch: Any) -> tuple[str, str, str]:
    """The (branch code, tax number, POS serial) an invoice is issued with, resolved for this branch right now.

    The sale stores these (#2025): a settings change tomorrow must not rewrite the identity on a document the
    customer already holds. A branch with no identity of its own resolves to empty strings and the paper refuses.
    """
    try:
        cfg = load_config(settings, branch)
    except ValueError:
        return "", "", ""
    return cfg.branch_code, cfg.rin, cfg.pos_serial
