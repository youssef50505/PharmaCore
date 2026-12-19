"""The document submitted to ETA carries the identity the invoice was issued under (#2593).

The paper already prints the frozen row (`document_identities`, #2245). The submission read `get_settings_dict(db)`
at build time, so the seller block sent to the authority was whatever the shop called itself when the queue got to
the invoice: edit Settings while anything is queued and one invoice has two sellers, the wrong one at ETA. The
outbox retries, so the window is not small - an invoice that fails tonight can be sent next week.

Measured on `984b653d` before this: frozen `tax_number` 774552901, settings changed to 999888777, submitted
`seller.rin` 999888777, and the paper still printed 774552901.

Environment: SQLite, stub ETA client that records the JSON body it is handed (the seam `test_einvoice_queue` uses).
"""
import json
from datetime import timedelta

from app.models import Branch, EtaOutbox, Medicine, SaleReturn, SaleReturnItem, SystemSetting
from app.modules.finance import einvoice_queue as q
from app.modules.finance.einvoice_client import EtaRetryableError
from app.shared.document_identity import SALE_RECEIPT, SALE_RETURN, freeze_identity
from app.shared.services import get_settings_dict
from tests.test_einvoice_queue import NOW, SETTINGS, FakeClient, db, make_sale, run  # noqa: F401

# what the shop was when the documents were issued
ISSUED = {
    "tax_number": "774552901", "eta_activity_code": "4772", "eta_pos_serial": "POS-1",
    "eta_branch_code": "0", "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main", "eta_branch_building": "1", "eta_branch_postal_code": "41511",
    "pharmacy_name_ar": "صيدلية الإسماعيلية",
}
# what the owner typed into Settings afterwards: every field the seller block carries, moved
TODAY = {
    "tax_number": "999888777", "eta_activity_code": "9999", "eta_pos_serial": "POS-9",
    "eta_branch_code": "7", "eta_branch_governorate": "Giza", "eta_branch_region_city": "Dokki",
    "eta_branch_street": "Other Street", "eta_branch_building": "88", "eta_branch_postal_code": "99999",
    "pharmacy_name_ar": "صيدلية تانية",
}


def _settings(db, values):  # noqa: F811
    for key, value in values.items():
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row is None:
            db.add(SystemSetting(key=key, value=value))
        else:
            row.value = value
    db.commit()


def _freeze(db, document_type, document_id):  # noqa: F811
    freeze_identity(db, document_type, document_id, get_settings_dict(db), db.get(Branch, 1))
    db.commit()


def _seller(client, index=0):
    return client.calls[index][0]["seller"]


def _sale(db, n):  # noqa: F811
    return make_sale(db, n)


def _return(db, sale):  # noqa: F811
    ret = SaleReturn(sale_id=sale.id, branch_id=1, user_id=1, refund_method="cash", refund_amount=100.0,
                     created_at=NOW)
    db.add(ret)
    db.flush()
    item = sale.items[0]
    db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=item.medicine_id, unit=item.unit,
                          unit_price=item.unit_price, quantity=item.quantity, amount=item.line_total))
    db.commit()
    return ret


def test_the_submitted_sale_carries_the_identity_it_was_issued_under(db):  # noqa: F811
    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    _settings(db, TODAY)  # the owner edits Settings while the outbox holds this invoice

    q.ingest(db, NOW)
    client = FakeClient()
    assert run(db, client)["sent"] == 1

    seller = _seller(client)
    assert seller["rin"] == "774552901", "the submission names the seller the invoice was issued under"
    assert seller["activityCode"] == "4772"
    assert seller["deviceSerialNumber"] == "POS-1"
    assert seller["branchCode"] == "0"
    assert seller["companyTradeName"] == "صيدلية الإسماعيلية"
    address = seller["branchAddress"]
    assert (address["governate"], address["regionCity"], address["street"]) == ("Ismailia", "Ismailia", "Main")
    assert (address["buildingNumber"], address["postalCode"]) == ("1", "41511")
    assert "999888777" not in json.dumps(client.calls, ensure_ascii=False), "no field of today's identity is sent"
    assert db.query(EtaOutbox).one().identity_frozen is True


def test_the_submitted_return_carries_the_identity_the_return_was_issued_under(db):  # noqa: F811
    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    q.ingest(db, NOW)
    run(db, FakeClient())  # the sale receipt is sent, so the return has something to reference

    ret = _return(db, sale)
    _freeze(db, SALE_RETURN, ret.id)
    _settings(db, TODAY)

    client = FakeClient()
    q.enqueue_return_receipt(db, ret, now=NOW)
    assert run(db, client)["sent"] == 1
    seller = _seller(client)
    assert seller["rin"] == "774552901", "a return is submitted under the identity it was issued under"
    assert seller["branchAddress"]["street"] == "Main"
    assert seller["deviceSerialNumber"] == "POS-1"


def test_a_document_with_no_frozen_row_is_flagged_and_says_which_identity_it_used(db):  # noqa: F811
    """A sale written before the identity table existed: send it, but never let it pass as issued under today's."""
    _settings(db, ISSUED)
    sale = _sale(db, 1)  # no freeze: nothing was recorded at issue
    _settings(db, TODAY)

    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    assert row.identity_frozen is False, "a submission built from live settings is marked, not silent"

    client = FakeClient()
    run(db, client)
    assert _seller(client)["rin"] == "999888777", "the documented fallback is today's settings"
    assert "identity not frozen" in (row.last_error or "").lower() or row.identity_frozen is False


def test_a_blocked_row_rebuilt_next_week_still_uses_the_issued_identity(db):  # noqa: F811
    """The retry window: a row blocked tonight and repaired next week must not acquire next week's seller."""
    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    medicine = db.get(Medicine, 1)
    medicine.egs_tax_code, medicine.barcode = "", ""
    db.commit()

    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    assert row.status == "blocked", row.last_error

    medicine.egs_tax_code, medicine.barcode = "EG-100001-0001", "6221234567890"
    db.commit()
    _settings(db, TODAY)  # a week passes and Settings moved

    assert q.retry_blocked(db, NOW) == 1
    client = FakeClient()
    assert run(db, client)["sent"] == 1
    seller = _seller(client)
    assert seller["rin"] == "774552901", "the rebuilt document keeps the identity the sale was issued under"
    assert seller["branchAddress"]["street"] == "Main"
    assert db.query(EtaOutbox).one().identity_frozen is True


def test_a_queued_row_retried_next_week_sends_the_same_identity(db):  # noqa: F811
    """A receipt ETA did not take tonight goes out next week as the same document, seller included."""
    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    q.ingest(db, NOW)
    stored = db.query(EtaOutbox).one().payload

    _settings(db, TODAY)
    client = FakeClient([EtaRetryableError("ETA is down", retry_after=60)])
    assert run(db, client)["retry"] == 1
    assert db.query(EtaOutbox).one().payload == stored, "a retry resends the stored document"

    later = FakeClient()
    assert q.process_due(db, lambda cfg: later, lambda cfg: None, NOW + timedelta(minutes=5))["sent"] == 1
    assert _seller(later)["rin"] == "774552901"
    assert _seller(later)["branchAddress"]["street"] == "Main"


def test_a_queued_receipt_still_goes_out_after_the_owner_edits_the_address(db):  # noqa: F811
    """The send needs the connection, not today's settings: an invoice issued under a complete identity is not
    stranded because somebody blanked a field in Settings afterwards."""
    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    q.ingest(db, NOW)
    _settings(db, {"eta_branch_street": "", "eta_branch_building": "", "eta_branch_governorate": ""})

    client = FakeClient()
    assert run(db, client)["sent"] == 1, "the queued receipt is still sendable"
    assert _seller(client)["branchAddress"]["street"] == "Main", "and it carries the identity it was issued under"


def test_the_preview_screen_names_the_seller_the_paper_names(db):  # noqa: F811
    """The POS preview answers with the frozen identity too, so screen, paper and submission agree (#2593)."""
    from types import SimpleNamespace

    from app.modules.finance.einvoice_service import sale_payload

    _settings(db, ISSUED)
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)
    _settings(db, TODAY)

    owner = SimpleNamespace(id=1, role="owner", branch_id=1)
    out = sale_payload(db, sale.id, SimpleNamespace(), owner)
    assert out["payload"]["seller"]["rin"] == "774552901"
    assert out["payload"]["seller"]["branchAddress"]["street"] == "Main"


def test_the_queue_shows_which_submissions_cannot_prove_their_identity(db):  # noqa: F811
    """The owner has to be able to see a submission built from live settings, not trust it (#2593)."""
    from types import SimpleNamespace

    from app.modules.finance.einvoice_service import list_queue

    _settings(db, ISSUED)
    unfrozen = _sale(db, 1)  # nothing was frozen at issue
    frozen_sale = _sale(db, 2)
    _freeze(db, SALE_RECEIPT, frozen_sale.id)
    q.ingest(db, NOW)

    summary = q.queue_summary(db, now=NOW)
    assert summary["identity_not_frozen"] == 1, "one of the two receipts cannot prove its identity"

    items = list_queue(db, None, 10, None, SimpleNamespace(id=1, role="owner", branch_id=1))["items"]
    by_receipt = {i["receipt_number"]: i["identity_frozen"] for i in items}
    assert by_receipt[unfrozen.invoice_number] is False
    assert by_receipt[frozen_sale.invoice_number] is True


def test_a_sale_rung_before_the_shop_had_an_identity_goes_out_from_settings_and_is_flagged(db):  # noqa: F811
    """A sale made while ETA was unconfigured froze a row of empty fields: nothing was recorded at issue, so there is
    no identity to honour. It goes out under today's settings once they exist, and says so."""
    _settings(db, {key: "" for key in ISSUED})  # the shop has configured nothing yet
    sale = _sale(db, 1)
    _freeze(db, SALE_RECEIPT, sale.id)  # the row exists, and it holds nothing
    _settings(db, ISSUED)  # the owner configures ETA afterwards

    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    assert row.status == "queued", row.last_error
    assert row.identity_frozen is False, "a document issued with no identity cannot claim one"

    client = FakeClient()
    assert run(db, client)["sent"] == 1
    assert _seller(client)["rin"] == "774552901", "sent from the settings the shop has now"
