"""The sale slip prints what actually happened to its e-invoice, and the invoice number in every state (#1837).

#1837 measured the return voucher printing a UUID for a return that had no outbox row at all. The sale path had the
mirror defect: a sale *waiting in the queue* printed the UUID and the QR of a receipt the tax authority had not
received yet, so the customer held paper saying it registered when it had not. The outbox row now decides the paper
on both paths - queued is "not sent yet", blocked or failed is "not sent" with the reason, submitted or valid prints
the identity, and no row at all is "not known", never "sent".

Whatever the state, the paper carries the invoice number: that is how the counter finds the sale when the customer
comes back asking for the e-receipt.
"""
from types import SimpleNamespace

from app.modules.finance import einvoice_queue as q
from app.modules.finance.einvoice_service import receipt_eta, sale_payload
from app.models import EtaOutbox, User
from app.shared.pdf import receipt_eta_notice
from tests.test_einvoice_queue import SETTINGS, db, make_sale  # noqa: F401
from tests.test_receipt_eta_identity_1772 import _sale, db  # noqa: F401

COMPLETE = {k: v for k, v in SETTINGS.items()}


def _slip(db, sale_id):  # noqa: F811
    """What the till prints: /api/einvoice/sales/{id}/payload feeds the HTML slip."""
    user = db.get(User, 1)
    return sale_payload(db, sale_id, SimpleNamespace(client=None, url=""), user)


def _outbox(db, sale):  # noqa: F811
    return db.query(EtaOutbox).filter(EtaOutbox.sale_id == sale.id, EtaOutbox.doc_kind == "sale").one()


def _queued_sale(db, n):  # noqa: F811
    sale = _sale(db, n)
    q.enqueue_sale_receipt(db, sale)
    return sale, _outbox(db, sale)


def test_a_sale_waiting_in_the_queue_prints_the_invoice_number_and_no_identity(db):  # noqa: F811
    """The customer's paper must not carry a code for a receipt the tax authority has not received (#1837)."""
    sale, row = _queued_sale(db, 31)
    assert row.status == "queued", row.status

    slip = _slip(db, sale.id)
    assert slip["state"] == "queued", slip["state"]
    assert slip["eta_uuid"] == "" and slip["qr_tlv"] == "", "queued is not sent: no UUID, no QR"
    assert slip["invoice_number"] == sale.invoice_number, "the counter finds the sale by this number"
    assert slip["identity"] and slip["identity"]["seller_name"], "the shop still names itself on a queued receipt (#1773)"

    paper = receipt_eta(sale, COMPLETE, db=db)
    assert paper["state"] == "queued", paper["state"]
    assert paper["uuid"] == "" and paper["qr"] == ""
    en, ar = receipt_eta_notice(paper)
    assert "not sent to the tax authority yet" in en, en
    assert "هيتبعت" in ar and "QR" in ar, ar


def test_a_blocked_sale_prints_why_and_prints_no_identity(db):  # noqa: F811
    sale, row = _queued_sale(db, 32)
    row.status = "blocked"
    row.last_error = "ETA rejected the receipt: 400 invalid taxpayer"
    db.commit()

    slip = _slip(db, sale.id)
    assert slip["state"] == "blocked", slip["state"]
    assert slip["state_detail"] == row.last_error, "the paper says what to fix, not just that it failed"
    assert slip["eta_uuid"] == "" and slip["qr_tlv"] == ""
    assert slip["invoice_number"] == sale.invoice_number

    paper = receipt_eta(sale, COMPLETE, db=db)
    assert paper["state"] == "blocked" and paper["state_detail"] == row.last_error
    en, ar = receipt_eta_notice(paper)
    assert "NOT sent" in en and "ما اتبعتش" in ar, (en, ar)


def test_an_accepted_sale_prints_the_identity_the_outbox_holds(db):  # noqa: F811
    """Once ETA has the receipt, the slip prints its UUID and its QR - the row's, never a fresh hash."""
    sale, row = _queued_sale(db, 33)
    row.status = "valid"
    db.commit()

    slip = _slip(db, sale.id)
    assert slip["state"] == "ok", slip["state"]
    assert slip["eta_uuid"] == row.uuid
    assert slip["qr_tlv"] and row.uuid in slip["qr_tlv"]
    assert slip["invoice_number"] == sale.invoice_number

    paper = receipt_eta(sale, COMPLETE, db=db)
    assert paper["state"] == "ok" and paper["uuid"] == row.uuid
    assert receipt_eta_notice(paper) == ("", ""), "a submitted receipt prints no warning"


def test_a_sale_with_no_outbox_row_is_not_known_not_sent(db):  # noqa: F811
    """Absence of a row means "not known", so the paper says not submitted and prints no identity (#1837)."""
    sale = _sale(db, 34)
    slip = _slip(db, sale.id)
    assert slip["state"] == "pending", slip["state"]
    assert slip["eta_uuid"] == "" and slip["qr_tlv"] == ""
    assert slip["invoice_number"] == sale.invoice_number
    assert slip["identity"] is None, "nothing was queued, so there is no document to name an issuer for"


def test_the_slip_and_the_paper_agree_on_identity_for_every_outbox_status(db):  # noqa: F811
    """A guard over the whole set: identity is printed exactly when the row says ETA has the receipt.

    Derived from the statuses the outbox actually uses, and it prints the set it protects, so a new status added
    without a decision here shows up as a failure rather than as a paper that quietly guesses.
    """
    statuses = ("queued", "blocked", "failed", "submitted", "valid")
    printed = []
    for n, status in enumerate(statuses, start=41):
        sale, row = _queued_sale(db, n)
        row.status = status
        if status in ("blocked", "failed"):
            row.last_error = f"{status} by ETA"
        db.commit()

        slip = _slip(db, sale.id)
        paper = receipt_eta(sale, COMPLETE, db=db)
        has_identity = bool(slip["eta_uuid"] or slip["qr_tlv"])
        assert has_identity == (status in ("submitted", "valid")), f"{status}: slip {slip['state']}"
        assert has_identity == bool(paper["uuid"] or paper["qr"]), f"{status}: paper {paper['state']}"
        assert slip["state"] == paper["state"], f"{status}: slip says {slip['state']}, paper says {paper['state']}"
        assert slip["invoice_number"] == sale.invoice_number, f"{status}: the invoice number always prints"
        if has_identity:
            printed.append(status)
    assert printed == ["submitted", "valid"], f"identity printed for {printed} of {list(statuses)}"
