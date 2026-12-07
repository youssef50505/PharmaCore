"""The paper, the screen and the outbox print one UUID, and a return prints its own (#1772, #1774, #1775).

Measured before this: the paper built its receipt with previousUUID empty while the outbox built it with the POS
chain, so every receipt after the first printed a UUID the tax authority never received - and the customer's QR
pointed at a document that does not exist.
"""
import json
from types import SimpleNamespace

import pytest

from app.models import EtaOutbox, Sale, SaleReturn, SaleReturnItem
from app.modules.finance import einvoice_queue as q
from app.modules.finance.einvoice_service import receipt_eta, return_receipt_eta
from app.shared.pdf import sold_unit_qty
from tests.test_einvoice_queue import NOW, SETTINGS, db, make_sale  # noqa: F401


def _sale(db, n):  # noqa: F811
    from app.modules.finance.einvoice_queue import _sale_for_receipt
    sale = make_sale(db, n)
    return _sale_for_receipt(db, sale.id)


def _row(db, sale_id):  # noqa: F811
    return db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "sale", EtaOutbox.sale_id == sale_id).one()


def test_a_reprint_prints_the_same_uuid_after_the_queue_moved_on(db):  # noqa: F811
    """A reprint months later, after ETA accepted the receipt, still prints the UUID ETA has."""
    first = _sale(db, 1)
    q.ingest(db, NOW)
    row = _row(db, first.id)
    row.status, row.submission_uuid, row.long_id = "valid", "SUB-1", "LONG-1"
    db.commit()
    again = receipt_eta(db.get(Sale, first.id), SETTINGS, db=db)
    assert again["uuid"] == row.uuid
    assert again["qr"] and row.uuid in again["qr"]


def test_a_return_receipt_carries_its_own_uuid_and_qr(db):  # noqa: F811
    """#1774: the return is its own document at ETA, so its paper prints its own UUID, not the sale's."""
    sale = _sale(db, 1)
    q.ingest(db, NOW)
    sale_row = _row(db, sale.id)
    ret = SaleReturn(sale_id=sale.id, branch_id=1, user_id=1, refund_method="cash", refund_amount=100.0,
                     created_at=NOW)
    db.add(ret)
    db.flush()
    item = sale.items[0]
    db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=item.medicine_id, unit=item.unit,
                          unit_price=item.unit_price, quantity=item.quantity, amount=item.line_total))
    db.commit()
    from datetime import timedelta
    q.ingest(db, NOW + timedelta(minutes=1))
    ret_row = db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == ret.id).one()
    # The return is read after ETA took it: a paper in the queue prints no identity at all, by #1837 - "the customer's
    # paper must not carry a code for a receipt the tax authority has not received". What this test is here for is
    # whose UUID the voucher prints, and that question only has an answer once the document has one.
    ret_row.status, ret_row.submission_uuid, ret_row.long_id = "valid", "SUB-R1", "LONG-R1"
    db.commit()

    eta = return_receipt_eta(db, db.get(SaleReturn, ret.id), SETTINGS)
    assert eta["uuid"] == ret_row.uuid, "the return paper prints the return's own UUID"
    assert eta["uuid"] != sale_row.uuid
    assert eta["qr"] and ret_row.uuid in eta["qr"]
    payload = json.loads(ret_row.payload)
    assert payload["header"]["referenceUUID"] == sale_row.uuid


def test_a_box_is_never_two_boxs():
    """#1775: the unit words are the ones the rest of the paper uses."""
    line = SimpleNamespace(sold_unit="box", sold_quantity=2, quantity=2, unit="box", tablets_per_strip=0)
    assert sold_unit_qty(line) == "2 boxes"
    one = SimpleNamespace(sold_unit="box", sold_quantity=1, quantity=1, unit="box", tablets_per_strip=0)
    assert sold_unit_qty(one) == "1 box"
    strips = SimpleNamespace(sold_unit="strip", sold_quantity=3, quantity=3, unit="box", tablets_per_strip=10)
    assert sold_unit_qty(strips) == "3 strips (30 tablets)"


def test_the_sale_queues_its_receipt_so_the_paper_prints_the_real_uuid(db):  # noqa: F811
    """#1772: the row is created when the sale is made, so the paper carries the UUID ETA received, not a fresh hash.

    Read once ETA has taken the receipt: a paper still in the queue prints no identity at all (#1837). What #1772 is
    about is which UUID the paper prints, and the queue is where that UUID is minted - not where it is printed."""
    first = _sale(db, 1)
    second = _sale(db, 2)
    q.enqueue_sale_receipt(db, first)
    q.enqueue_sale_receipt(db, second)
    row2 = _row(db, second.id)
    row2.status, row2.submission_uuid, row2.long_id = "valid", "SUB-2", "LONG-2"
    db.commit()
    printed = receipt_eta(second, SETTINGS, db=db)
    assert printed["uuid"] == row2.uuid, "the paper prints the UUID the outbox holds"
    assert row2.uuid in printed["qr"]
    assert row2.previous_uuid == _row(db, first.id).uuid, "the second receipt chains to the first"
    assert db.get(Sale, second.id).eta_uuid == row2.uuid


def test_a_sale_with_no_queued_receipt_prints_no_qr(db):  # noqa: F811
    """The honest blank: no row means no UUID, never one we cannot stand behind."""
    sale = _sale(db, 3)
    eta = receipt_eta(sale, SETTINGS, db=db)
    assert eta["uuid"] == ""
    assert eta["qr"] == ""


def test_a_receipt_that_cannot_be_built_never_fails_the_sale(db, monkeypatch):  # noqa: F811
    """The sale is already committed; a broken builder is logged and the paper says 'not submitted'."""
    sale = _sale(db, 4)

    def boom(*a, **k):
        raise RuntimeError("the signer exploded")

    monkeypatch.setattr(q, "build_sale_receipt", boom)
    q.enqueue_sale_receipt_quietly(db, sale)  # must not raise
    assert db.query(EtaOutbox).filter(EtaOutbox.sale_id == sale.id).count() == 0
