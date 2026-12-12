"""#1787 - a lot with no supplier on it cannot be "returned to the supplier": the screen promised a credit that never came.

`POST /api/expirations/{id}/action?action=return_supplier` cleared the stock and marked the lot returned, and wrote a
single stock movement with no reference - no credit note, no expense, no ledger entry. 225.00 left the shelf and
nothing anywhere recorded where it went, while the confirm text said the supplier's balance would be credited.

A lot with no supplier is ordinary: opening stock from a catalogue import is written as an adjustment_in, and stock
that arrived by a branch transfer has no supplier either. The refusal names the way out (dispose it, which books the
loss), and the row now carries `supplier_id` so the page can leave the button off instead of letting the pharmacist
click into a refusal.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_nosup1787_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'nosup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, MedicineBatch, StockMovement, Supplier, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from test_inventory_page_matrix import Api  # noqa: E402


@pytest.fixture(scope="module")
def api():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    with TestClient(app) as client:
        yield Api(client)


def _counts() -> dict:
    db = SessionLocal()
    try:
        return {"movements": db.query(StockMovement).count(), "expenses": db.query(Expense).count(),
                "credit_notes": db.query(SupplierCreditNote).count()}
    finally:
        db.close()


def _status(batch_id: int) -> str:
    db = SessionLocal()
    try:
        return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().status
    finally:
        db.close()


def _give_supplier(batch_id: int) -> int:
    db = SessionLocal()
    try:
        sup = db.query(Supplier).first()
        db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).update({"supplier_id": sup.id})
        db.commit()
        return sup.id
    finally:
        db.close()


def _expiry_row(api, batch_id: int) -> dict:
    body = api.call("admin", "GET", "/api/expirations", limit=500).json()
    for rows in body["buckets"].values():
        for row in rows:
            if row["id"] == batch_id:
                return row
    raise AssertionError(f"batch {batch_id} is not on the expirations page")


def test_a_lot_with_no_supplier_is_refused_and_nothing_leaves_the_shelf(api):
    batch = api.expired_batch(api.medicine(name_en="No Supplier Med"), quantity=5, days_ago=3, purchase_price=45.0)
    before = _counts()

    r = api.call("admin", "POST", f"/api/expirations/{batch}/action", action="return_supplier")

    assert r.status_code == 400, r.text
    assert r.json()["code"] == "batch_has_no_supplier", r.text
    assert api.quantity(batch) == 5, "the stock must stay on the shelf when the return is refused"
    assert _status(batch) == "expired", "the lot is not marked returned"
    assert _counts() == before, "a refused action writes no movement, no expense and no credit note"

    # the page can leave the button off: the row says the lot has no supplier
    assert _expiry_row(api, batch)["supplier_id"] is None


def test_a_lot_with_a_supplier_still_returns_and_credits_the_supplier(api):
    batch = api.expired_batch(api.medicine(name_en="Supplier Med"), quantity=2, days_ago=3, purchase_price=45.0)
    supplier_id = _give_supplier(batch)

    r = api.call("admin", "POST", f"/api/expirations/{batch}/action", action="return_supplier")

    assert r.status_code == 200, r.text
    assert api.quantity(batch) == 0
    db = SessionLocal()
    try:
        notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == batch).all()
    finally:
        db.close()
    assert len(notes) == 1, "the working path still books the credit note"
    assert notes[0].supplier_id == supplier_id
