"""The paper says what the system is doing, and the three not-submitted states look different (#1780, #1781)."""
from app.modules.finance.einvoice_service import receipt_eta
from app.shared.pdf import receipt_eta_notice, receipt_identity_rows
from tests.test_receipt_eta_identity_1772 import _sale, db  # noqa: F401
from tests.test_einvoice_queue import NOW, SETTINGS, db, make_sale  # noqa: F401

OFF = {**SETTINGS, "eta_enabled": "false"}
NO_RIN = {**SETTINGS, "tax_number": ""}
COMPLETE = {k: v for k, v in SETTINGS.items()}


def test_sending_off_prints_no_eta_identity_at_all(db):  # noqa: F811
    """A pharmacy that switched sending off still sells; its paper must not read as an e-receipt."""
    sale = _sale(db, 1)
    eta = receipt_eta(sale, OFF, db=db)
    assert eta["state"] == "disabled"
    for key in ("rin", "branch_code", "pos_serial", "uuid", "qr"):
        assert eta[key] == "", f"{key} must not print when nothing is being sent"
    assert receipt_identity_rows(eta) == [], "no identity block at all"
    en, ar = receipt_eta_notice(eta)
    assert "switched off" in en and "مقفول" in ar


def test_not_configured_is_a_different_paper_from_switched_off(db):  # noqa: F811
    sale = _sale(db, 2)
    eta = receipt_eta(sale, NO_RIN, db=db)
    assert eta["state"] == "missing"
    assert "tax_number" in eta["state_detail"]
    assert eta["uuid"] == "" and eta["qr"] == ""
    en, ar = receipt_eta_notice(eta)
    assert "not configured" in en and "ناقص إعداد" in ar
    assert "switched off" not in en


def test_a_receipt_that_is_simply_not_sent_yet_says_so(db):  # noqa: F811
    sale = _sale(db, 3)
    eta = receipt_eta(sale, COMPLETE, db=db)
    assert eta["state"] == "pending"
    assert eta["uuid"] == "" and eta["qr"] == ""
    assert "not submitted yet" in receipt_eta_notice(eta)[0]


def test_a_submitted_receipt_carries_the_full_seller_address(db):  # noqa: F811
    """#1781: the paper prints the address the document to ETA carries, not the street alone."""
    from app.modules.finance import einvoice_queue as q

    sale = _sale(db, 4)
    q.enqueue_sale_receipt(db, sale)
    eta = receipt_eta(sale, COMPLETE, db=db)
    assert eta["state"] == "ok"
    address = eta["seller_address"]
    for part in (SETTINGS["eta_branch_street"], SETTINGS["eta_branch_building"],
                 SETTINGS["eta_branch_region_city"], SETTINGS["eta_branch_governorate"]):
        assert part in address, f"{part} is on the document ETA receives, so it belongs on the paper"
    assert receipt_eta_notice(eta) == ("", "")
    assert receipt_identity_rows(eta), "a submitted e-receipt still prints its identity block"
