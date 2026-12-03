"""A blocked return receipt comes back into the queue once its sale has an ETA receipt (D19).

A return whose sale was made before e-receipts started is stored blocked ("the original sale has no ETA
receipt"). Nothing ever looked at it again: ingest skips a sale/return that already has an outbox row, and
retry_blocked only rebuilt sale receipts. So moving eta_start_at earlier brought the sale's receipt but the
return receipt stayed blocked forever, and a blocked return has no reissue path either.
"""
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_ret_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'r.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, EtaOutbox, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, SystemSetting, User  # noqa: E402
from app.modules.finance import einvoice_queue as q  # noqa: E402

BASE = {
    "eta_enabled": "true", "tax_number": "774552901",
    "pharmacy_name_ar": "صيدلية", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main", "eta_branch_building": "1",
}
NOW = datetime(2026, 3, 1, 12, 0, 0)


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    s = SessionLocal()
    s.add(Branch(id=1, code="MAIN", name_en="Main", name_ar="الرئيسي"))
    s.add(User(id=1, username="u", full_name_en="U", full_name_ar="U", password_hash="x", role="admin", branch_id=1))
    s.add(Medicine(id=1, name_en="Panadol", name_ar="بنادول", egs_tax_code="EG-100001-0001", barcode="6221234567890"))
    for k, v in dict(BASE, eta_start_at="2026-02-01T00:00:00").items():
        s.add(SystemSetting(key=k, value=v))
    s.commit()
    yield s
    s.close()


def make_old_sale(db):
    """A sale from before eta_start_at, with a return made after it."""
    sale = Sale(invoice_number="INV-1", branch_id=1, cashier_id=1, subtotal=100.0, discount_amount=0.0,
                tax_amount=0.0, total_amount=100.0, amount_paid=100.0, payment_method="cash", status="completed",
                created_at=datetime(2026, 1, 15, 10, 0, 0), eta_status="pending_config")
    db.add(sale)
    db.flush()
    item = SaleItem(sale_id=sale.id, medicine_id=1, medicine_name_en="Panadol", medicine_name_ar="بنادول",
                    quantity=2, unit="box", unit_price=50.0, line_total=100.0)
    db.add(item)
    ret = SaleReturn(sale_id=sale.id, branch_id=1, user_id=1, refund_method="cash", refund_amount=50.0,
                     created_at=datetime(2026, 2, 5, 10, 0, 0))
    db.add(ret)
    db.flush()
    db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=1, unit="box",
                          unit_price=50.0, quantity=1, amount=50.0))
    db.commit()
    return sale, ret


def move_start_earlier(db):
    db.query(SystemSetting).filter_by(key="eta_start_at").update({"value": "2026-01-01T00:00:00"})
    db.commit()


def test_blocked_return_is_requeued_once_its_sale_has_a_receipt(db):
    make_old_sale(db)
    q.ingest(db, NOW)
    retrow = db.query(EtaOutbox).filter_by(doc_kind="return").one()
    assert retrow.status == "blocked" and "no ETA receipt" in retrow.last_error

    move_start_earlier(db)
    assert q.ingest(db, NOW)["sales"] == 1  # the old sale gets its receipt now
    sale_row = db.query(EtaOutbox).filter_by(doc_kind="sale").one()
    assert sale_row.status == "queued"

    assert q.retry_blocked(db, NOW) == 1
    retrow = db.query(EtaOutbox).filter_by(doc_kind="return").one()  # the blocked row was replaced
    assert retrow.status == "queued"
    assert retrow.uuid and retrow.previous_uuid == sale_row.uuid  # chained on the sale receipt it references
    assert db.query(EtaOutbox).filter_by(doc_kind="return").count() == 1  # the blocked row was replaced, not duplicated


def test_blocked_refund_and_invoice_less_return_stay_put(db):
    sale, ret = make_old_sale(db)
    q.ingest(db, NOW)
    # a stand-alone return (no invoice) can never reference a sale receipt
    db.add(SaleReturn(sale_id=None, branch_id=1, user_id=1, refund_method="cash", refund_amount=10.0,
                      created_at=datetime(2026, 2, 6, 10, 0, 0)))
    db.commit()
    q.ingest(db, NOW)
    assert db.query(EtaOutbox).filter_by(doc_kind="return").count() == 2
    assert q.retry_blocked(db, NOW) == 0  # no sale receipt yet, so nothing to rebuild
    assert db.query(EtaOutbox).filter_by(doc_kind="return", status="blocked").count() == 2

    move_start_earlier(db)
    q.ingest(db, NOW)
    assert q.retry_blocked(db, NOW) == 1  # only the return with an invoice
    rows = db.query(EtaOutbox).filter_by(doc_kind="return").all()
    assert sorted((r.status, r.sale_id is None) for r in rows) == [("blocked", True), ("queued", False)]
