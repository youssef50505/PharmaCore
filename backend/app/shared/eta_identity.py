"""Who the shop is on an ETA document, resolved in one place.

The e-receipt submission (`modules/finance/einvoice_config.load_config`) and the identity a printed document is
frozen against (`shared/document_identity.freeze_identity`) must resolve the same fields the same way: two copies of
the `eta_rin` fallback or of the street fallback to the branch address is how the paper and the submission start
disagreeing about who issued the document (#2245).

This lives in `shared` rather than in the finance module because `shared` may not import `modules`
(`tests/test_architecture_layout.py`), and the frozen row is read from `shared`.
"""
import re
from typing import Any, Mapping

DEFAULT_ACTIVITY_CODE = "4772"  # retail sale of pharmaceutical goods; confirm against the ETA profile


def digits_only(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def branch_setting(settings: Mapping[str, str], key: str, branch_id: int | None = None, default: str = "") -> str:
    """`{key}_{branch_id}` before the shared value: a pharmacy with two branches sends each one's own identity.

    A hand-written copy of this lookup is what let branch 2 send branch 1's identity (#2110), so there is one copy.
    """
    if branch_id is not None:
        override = (settings.get(f"{key}_{branch_id}") or "").strip()
        if override:
            return override
    return (settings.get(key) or default).strip()


def branch_identity(settings: Mapping[str, str], branch: Any = None) -> dict[str, str]:
    """The identity a document is issued under, resolved per branch.

    `branch` only needs `.id` and `.address`. The street falls back to the branch's own address when the ETA street
    setting is empty, which is the address the paper has always printed.
    """
    branch_id = getattr(branch, "id", None)
    street = branch_setting(settings, "eta_branch_street", branch_id) or (getattr(branch, "address", "") or "").strip()
    return {
        "rin": digits_only(settings.get("eta_rin") or settings.get("tax_number")),
        "activity_code": branch_setting(settings, "eta_activity_code", default=DEFAULT_ACTIVITY_CODE),
        "pos_serial": branch_setting(settings, "eta_pos_serial", branch_id),
        "branch_code": branch_setting(settings, "eta_branch_code", branch_id),
        "governorate": branch_setting(settings, "eta_branch_governorate", branch_id),
        "region_city": branch_setting(settings, "eta_branch_region_city", branch_id),
        "street": street,
        "building_number": branch_setting(settings, "eta_branch_building", branch_id),
        "postal_code": branch_setting(settings, "eta_branch_postal_code", branch_id),
    }
