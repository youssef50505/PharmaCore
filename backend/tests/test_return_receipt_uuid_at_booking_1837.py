"""The return voucher prints the UUID the return is submitted with, decided when the return is booked (#1837).

Measured before this on `ca1b8427`: a return rung at 07:25 printed UUID 82beccc6…, the ETA run then stored
e60b07f8…, and `select count(*) from eta_outbox where uuid like '82beccc6%'` was 0. A reprint printed a third
value. The sale slip was already right because a sale is queued when it is rung; a return was queued only by the
next ETA run, so at print time there was no row and `return_receipt_eta` built a throwaway document to fill the
block with an identity that exists in no table.

Environment: SQLite, no network. The service tests build the rows directly; the two route tests prove each return
route calls the booking-time enqueue. The paper is `build_return_receipt_pdf`, which renders the identity from the
same `eta` dict these tests assert on.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import EtaOutbox, Medicine, MedicineBatch, SaleReturn, SaleReturnItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.finance import einvoice_queue as q  # noqa: E402
from app.modules.finance.einvoice_service import return_receipt_eta  # noqa: E402
from app.shared.pdf import receipt_identity_rows  # noqa: E402
from tests.test_einvoice_queue import NOW, SETTINGS, db, make_sale  # noqa: F401


# --- the service layer: what is stored, and what the paper reads back ------------------------------------------
def _sale(db, n):  # noqa: F811
    from app.modules.finance.einvoice_queue import _sale_for_receipt
    sale = make_sale(db, n)
    return _sale_for_receipt(db, sale.id)


def _sale_row(db, sale_id):  # noqa: F811
    return db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "sale", EtaOutbox.sale_id == sale_id).one()


def _return(db, sale, when=NOW):  # noqa: F811
    ret = SaleReturn(sale_id=sale.id, branch_id=1, user_id=1, refund_method="cash", refund_amount=100.0,
                     created_at=when)
    db.add(ret)
    db.flush()
    item = sale.items[0]
    db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=item.medicine_id, unit=item.unit,
                          unit_price=item.unit_price, quantity=item.quantity, amount=item.line_total))
    db.commit()
    return ret


def _return_rows(db, ret_id):  # noqa: F811
    return (db.query(EtaOutbox)
            .filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == ret_id)
            .order_by(EtaOutbox.id).all())


def _printed(db, ret_id):  # noqa: F811
    return return_receipt_eta(db, db.get(SaleReturn, ret_id), SETTINGS)


def test_booking_the_return_queues_its_receipt_and_the_paper_prints_it(db):  # noqa: F811
    sale = _sale(db, 1)
    q.ingest(db, NOW)
    sale_row = _sale_row(db, sale.id)
    ret = _return(db, sale)

    row = q.enqueue_return_receipt(db, ret)
    assert row is not None, "booking a return queues its receipt"
    assert row.status == "queued", row.last_error

    rows = _return_rows(db, ret.id)
    assert len(rows) == 1, "exactly one return receipt per return"
    printed = _printed(db, ret.id)
    assert printed["uuid"] == row.uuid, "the voucher prints the stored UUID"
    assert row.uuid in printed["qr"], "the QR carries the same UUID"
    assert dict(receipt_identity_rows(printed))["E-receipt UUID"] == row.uuid, "the block names it"
    assert row.uuid != sale_row.uuid, "the return is a document of its own"
    assert row.previous_uuid == sale_row.uuid, "the return chains to the sale it references"


def test_the_run_after_booking_adds_no_second_identity(db):  # noqa: F811
    """The ETA run used to be the only thing that queued a return, and it stored a UUID of its own."""
    sale = _sale(db, 1)
    q.ingest(db, NOW)
    ret = _return(db, sale)
    uuid_at_booking = q.enqueue_return_receipt(db, ret).uuid

    q.ingest(db, NOW + timedelta(minutes=5))

    rows = _return_rows(db, ret.id)
    assert len(rows) == 1, "the run must not add a second return receipt"
    assert rows[0].uuid == uuid_at_booking, "the UUID is minted once, at booking"
    assert _printed(db, ret.id)["uuid"] == uuid_at_booking, "the reprint prints what the customer took home"


def test_a_reprint_after_eta_accepted_it_prints_the_same_uuid(db):  # noqa: F811
    sale = _sale(db, 1)
    q.ingest(db, NOW)
    ret = _return(db, sale)
    row = q.enqueue_return_receipt(db, ret)
    row.status, row.submission_uuid, row.long_id = "valid", "SUB-1", "LONG-1"
    db.commit()
    assert _printed(db, ret.id)["uuid"] == row.uuid


def test_booking_the_same_return_twice_keeps_one_identity(db):  # noqa: F811
    """A retried booking must not mint a second UUID, or the first customer's paper goes stale."""
    sale = _sale(db, 1)
    q.ingest(db, NOW)
    ret = _return(db, sale)
    first = q.enqueue_return_receipt(db, ret)
    again = q.enqueue_return_receipt(db, ret)
    assert again is not None and again.uuid == first.uuid
    assert len(_return_rows(db, ret.id)) == 1


def test_a_return_that_cannot_be_queued_prints_no_identity(db):  # noqa: F811
    """Sending off: no row, no UUID, and the block says the return is not submitted."""
    row = db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").first()
    row.value = "false"
    db.commit()
    try:
        sale = _sale(db, 1)
        ret = _return(db, sale)
        assert q.enqueue_return_receipt(db, ret) is None, "nothing is queued while sending is off"
        assert _return_rows(db, ret.id) == []
        printed = _printed(db, ret.id)
        assert printed["uuid"] == "", "no fabricated UUID on the paper"
        assert printed["qr"] == "", "no QR pointing at a document that does not exist"
        rows_on_paper = dict(receipt_identity_rows(printed))
        assert rows_on_paper.get("E-invoice") == "not submitted"
        assert "E-receipt UUID" not in rows_on_paper
    finally:
        row = db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").first()
        row.value = "true"
        db.commit()


# --- the routes: both return paths queue at booking -----------------------------------------------------------
class ReturnRouteQueuesAtBooking(unittest.TestCase):
    """Both routes book a return; each has to hand the paper a stored UUID, so each must queue on the way out.

    The enqueue itself is replaced with a recorder here: what the row it writes looks like is the service tests'
    subject, and an ETA document cannot be built against this suite's frozen clock (its dateTimeIssued would be in
    the future of the real clock and the queue would block the receipt).
    """

    @classmethod
    def setUpClass(cls):
        from app.core import clock
        from app.core.database import Base, SessionLocal, engine
        from app.main import app
        from app.modules.platform.seed import seed_database
        from fastapi.testclient import TestClient

        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        s = SessionLocal()
        try:
            seed_database(s)
            s.query(ShiftMember).delete()
            s.query(Shift).delete()
            med = Medicine(name_en="RET-ITEM", name_ar="صنف مرتجع", barcode="R1837-01",
                           purchase_price=4, selling_price=10, min_stock=0, egs_tax_code="EG-200002-02")
            s.add(med)
            s.flush()
            s.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="R1837-B1", quantity=100,
                                loose_units=0, initial_quantity=100, purchase_price=4,
                                expiry_date=clock.today() + timedelta(days=300), status="active"))
            s.commit()
            cls.med_id = med.id
        finally:
            s.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100.0,
            "items": [{"medicine_id": self.med_id, "quantity": 3}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _record(self):
        seen = []

        def recorder(session, ret, now=None):
            seen.append(getattr(ret, "id", None))

        original = q.enqueue_return_receipt_quietly
        q.enqueue_return_receipt_quietly = recorder
        self.addCleanup(setattr, q, "enqueue_return_receipt_quietly", original)
        return seen

    def test_the_sale_return_route_queues_the_receipt_when_it_books(self):
        sale = self._sell()
        seen = self._record()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "one back"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(seen, [r.json()["id"]], "the voucher's UUID is decided in the booking request")

    def test_the_return_invoice_route_queues_the_receipt_when_it_books(self):
        sale = self._sell()
        seen = self._record()
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": sale["id"], "refund_method": "cash",
            "items": [{"medicine_id": self.med_id, "quantity": 1}], "reason": "invoice return"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(seen, [r.json()["id"]], "the invoice return route queues it too")


if __name__ == "__main__":
    unittest.main()
