"""The paper says what the system is doing, and the three not-submitted states look different (#1780, #1781)."""
from app.modules.finance.einvoice_service import receipt_eta
from app.shared.pdf import receipt_eta_notice, receipt_identity_rows
from tests.test_receipt_eta_identity_1772 import _sale, db  # noqa: F401
from tests.test_einvoice_queue import NOW, SETTINGS, db, make_sale  # noqa: F401

OFF = {**SETTINGS, "eta_enabled": "false"}
NO_RIN = {**SETTINGS, "tax_number": ""}
COMPLETE = {k: v for k, v in SETTINGS.items()}


def test_sending_off_still_names_the_issuer_and_prints_no_e_receipt(db):  # noqa: F811
    """A pharmacy that switched sending off still sells, and its paper still says who issued it (#1828).

    #1780 was right that the paper must not read as a *submitted* e-receipt, and the UUID and the QR code are the two
    things only a submitted one has. The registration number, the branch code and the till serial are not e-receipt
    artefacts: hiding them left the customer holding an anonymous page, which is the P1 on the paper."""
    sale = _sale(db, 1)
    eta = receipt_eta(sale, OFF, db=db)
    assert eta["state"] == "disabled"
    assert eta["uuid"] == "" and eta["qr"] == "", "no e-receipt artefacts on a paper that is not one"
    rows = dict(receipt_identity_rows(eta))
    assert rows["Registration no. (RIN)"] == eta["rin"] != ""
    assert rows["POS serial"] == eta["pos_serial"] != ""
    # the branch code prints only when the branch has one: "0" is the column's default, not a code (#1829, #1828)
    assert ("Branch code" in rows) == (eta["branch_code"] not in ("", "0"))
    en, ar = receipt_eta_notice(eta)
    assert "switched off" in en and "مقفول" in ar


def test_not_configured_is_a_different_paper_from_switched_off(db):  # noqa: F811
    """Not configured and switched off are two different papers, and both still name the issuer (#1780, #1828)."""
    sale = _sale(db, 2)
    eta = receipt_eta(sale, NO_RIN, db=db)
    assert eta["state"] == "missing"
    assert "tax_number" in eta["state_detail"]
    assert eta["uuid"] == "" and eta["qr"] == ""
    en, ar = receipt_eta_notice(eta)
    assert "stopped" in en and "incomplete" in en, en
    assert "متوقف" in ar and "ناقصة" in ar, ar
    assert "switched off" not in en
    rows = dict(receipt_identity_rows(eta))
    assert rows["POS serial"] == eta["pos_serial"] != "", "the till that printed the paper is named on it"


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
    # the paper prints the identity of a receipt ETA has, so the row has to have been accepted first (#1837)
    from app.models import EtaOutbox
    db.query(EtaOutbox).filter(EtaOutbox.sale_id == sale.id).update({"status": "valid"})
    db.commit()
    eta = receipt_eta(sale, COMPLETE, db=db)
    assert eta["state"] == "ok"
    address = eta["seller_address"]
    for part in (SETTINGS["eta_branch_street"], SETTINGS["eta_branch_building"],
                 SETTINGS["eta_branch_region_city"], SETTINGS["eta_branch_governorate"]):
        assert part in address, f"{part} is on the document ETA receives, so it belongs on the paper"
    assert receipt_eta_notice(eta) == ("", "")
    assert receipt_identity_rows(eta), "a submitted e-receipt still prints its identity block"


# --- the slip, not the PDF ---------------------------------------------------
# The till prints the HTML slip; /api/einvoice/sales/{id}/payload is what feeds it. It answers the same question as
# the paper, from the same outbox row, so the two cannot disagree (#1780).

def _payload(db, sale_id):
    from types import SimpleNamespace

    from app.models import User
    from app.modules.finance.einvoice_service import sale_payload

    user = db.get(User, 1)
    return sale_payload(db, sale_id, SimpleNamespace(client=None, url=""), user)


def test_the_slip_is_told_sending_is_off_and_gets_no_qr(db, monkeypatch):  # noqa: F811
    from app.models import SystemSetting

    db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").update({"value": "false"})
    db.commit()
    sale = _sale(db, 11)
    out = _payload(db, sale.id)
    assert out["state"] == "disabled"
    assert out["qr_tlv"] == "" and out["qr_content"] == "" and out["eta_uuid"] == ""
    assert out["payload"] is None


def test_the_slip_is_told_which_setting_is_missing(db, monkeypatch):  # noqa: F811
    from app.models import SystemSetting

    db.query(SystemSetting).filter(SystemSetting.key == "tax_number").update({"value": ""})
    db.commit()
    sale = _sale(db, 12)
    out = _payload(db, sale.id)
    assert out["state"] == "missing"
    assert "tax_number" in out["state_detail"]
    assert out["qr_tlv"] == "", "a shop that cannot submit prints no code for the customer to scan"


def test_the_slip_prints_the_uuid_only_once_the_outbox_says_it_was_sent(db):  # noqa: F811
    """One UUID - the one ETA was given, never a fresh hash - and only after ETA has the receipt (#1837).

    This assertion used to be made on a *queued* row: the slip printed the UUID of a receipt the tax authority had not
    received yet. The row now decides the paper: queued is "not sent yet", submitted or valid prints the identity.
    """
    from app.models import EtaOutbox
    from app.modules.finance import einvoice_queue as q

    sale = _sale(db, 13)
    q.enqueue_sale_receipt(db, sale)
    row = db.query(EtaOutbox).filter(EtaOutbox.sale_id == sale.id, EtaOutbox.doc_kind == "sale").one()
    queued = _payload(db, sale.id)
    assert queued["state"] == "queued", queued["state"]
    assert queued["eta_uuid"] == "" and queued["qr_tlv"] == "", "a receipt in the queue is not one ETA holds"

    row.status = "valid"
    db.commit()
    out = _payload(db, sale.id)
    assert out["eta_uuid"] == row.uuid
    assert out["qr_tlv"] and row.uuid in out["qr_tlv"]
    assert out["payload"]["header"]["uuid"] == row.uuid


def test_a_sale_with_nothing_in_the_outbox_is_not_submitted_on_the_slip(db):  # noqa: F811
    sale = _sale(db, 14)
    out = _payload(db, sale.id)
    assert out["state"] == "pending"
    assert out["qr_tlv"] == "" and out["eta_uuid"] == ""


def test_the_missing_setting_prints_on_its_own_line_not_inside_the_arabic(db):  # noqa: F811
    """An inspector reads this paper: a Latin key spliced into an RTL sentence breaks the line's direction."""
    from app.shared.pdf import receipt_eta_detail

    eta = receipt_eta(_sale(db, 15), NO_RIN, db=db)
    assert "tax_number" not in receipt_eta_notice(eta)[1]
    assert receipt_eta_detail(eta).startswith("Missing: tax_number")
    assert receipt_eta_detail({**eta, "state": "disabled"}) == ""
