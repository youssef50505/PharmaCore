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


def _setting(settings: Mapping[str, str], key: str, branch_id: int | None = None, default: str = "") -> str:
    if branch_id is not None:
        override = (settings.get(f"{key}_{branch_id}") or "").strip()
        if override:
            return override
    return (settings.get(key) or default).strip()


def branch_identity(settings: Mapping[str, str], branch: Any = None) -> dict[str, str]:
    """The identity a document is issued under, resolved per branch.

    One resolver for both readers: the submission (`load_config`) and the row a printed paper is frozen against
    (`shared/document_identity.freeze_identity`). Two copies of the `eta_rin` fallback or of the street fallback to
    the branch address is how the paper and the submission start disagreeing about who issued the document, which is
    the defect the frozen row exists to prevent (#2245).
    """
    branch_id = getattr(branch, "id", None)
    street = _setting(settings, "eta_branch_street", branch_id) or (getattr(branch, "address", "") or "").strip()
    return {
        "rin": digits_only(settings.get("eta_rin") or settings.get("tax_number")),
        "activity_code": _setting(settings, "eta_activity_code", default=DEFAULT_ACTIVITY_CODE),
        "pos_serial": _setting(settings, "eta_pos_serial", branch_id),
        "branch_code": _setting(settings, "eta_branch_code", branch_id),
        "governorate": _setting(settings, "eta_branch_governorate", branch_id),
        "region_city": _setting(settings, "eta_branch_region_city", branch_id),
        "street": street,
        "building_number": _setting(settings, "eta_branch_building", branch_id),
        "postal_code": _setting(settings, "eta_branch_postal_code", branch_id),
    }


def load_config(settings: Mapping[str, str], branch: Any = None, env: Mapping[str, str] | None = None) -> EtaConfig:
    """Build the config for one branch. `branch` only needs `.id`, `.address`."""
    env = os.environ if env is None else env
    environment = (env.get("PHARMACORE_ETA_ENV") or "preprod").strip().lower()
    if environment not in ENVIRONMENTS:
        raise ValueError("PHARMACORE_ETA_ENV must be 'preprod' or 'prod'.")
    identity = branch_identity(settings, branch)
    return EtaConfig(
        enabled=(settings.get("eta_enabled") or "").strip().lower() in ("1", "true", "yes"),
        environment=environment,
        rin=identity["rin"],
        activity_code=identity["activity_code"],
        pos_serial=identity["pos_serial"],
        branch_code=identity["branch_code"],
        governorate=identity["governorate"],
        region_city=identity["region_city"],
        street=identity["street"],
        building_number=identity["building_number"],
        postal_code=identity["postal_code"],
        sale_receipt_type=_setting(settings, "eta_sale_receipt_type", default=codes.RECEIPT_TYPE_SALE),
        return_receipt_type=_setting(settings, "eta_return_receipt_type", default=codes.RECEIPT_TYPE_RETURN),
        client_id=(env.get("PHARMACORE_ETA_CLIENT_ID") or "").strip(),
        client_secret=(env.get("PHARMACORE_ETA_CLIENT_SECRET") or "").strip(),
        preshared_key=(env.get("PHARMACORE_ETA_PRESHARED_KEY") or "").strip(),
        os_version=(env.get("PHARMACORE_ETA_OS_VERSION") or "windows").strip(),
        model_framework=(env.get("PHARMACORE_ETA_MODEL_FRAMEWORK") or "1").strip(),
        signer_command=(env.get("PHARMACORE_ETA_SIGNER_COMMAND") or "").strip(),
    )
