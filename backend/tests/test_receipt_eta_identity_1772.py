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
    assert ret_row.status == "queued", ret_row.last_error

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
