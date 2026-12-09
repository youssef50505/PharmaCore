"""A credit sale and its return have to land the same amount on the ledger as on the customer's balance.

The owner reads both: the receivables figure comes from the customer cards, the balance sheet's 1100 comes from the
journal. A return that reduced one and not the other leaves the books disagreeing with the customer list, and the
difference is invisible until someone reconciles by hand. This checks the two move by the same amount, sale first and
return second.
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_creditledger_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.clock import today as clock_today  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "assistant": ("assistant", "assist123")}


def _setup():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        db.query(ShiftMember).delete()
        db.query(Shift).delete()
        db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").update({SystemSetting.value: "14"})
        db.query(Medicine).update({Medicine.tax_treatment: "shop", Medicine.tax_reason_code: "shop_default"})
        db.commit()
    finally:
        db.close()
    client = TestClient(app)
    headers = login_headers(client, LOGINS)
    branch = client.post("/api/auth/login", json={"username": "assistant", "password": "assist123"}).json()["user"]["branch_id"]
    r = client.post("/api/shifts/open", json={"opening_cash": 0}, headers=headers["shift_manager"])
    assert r.status_code == 200, r.text
    return client, headers, branch


def _receivable_in_journal():
    db = SessionLocal()
    try:
        first = clock_today().replace(day=1)
        rows = ledger.trial_balance(ledger.journal(db, first, clock_today()))["accounts"]
        row = next((r for r in rows if r["code"] == "1100"), None)
        return Decimal(str(row["balance"])) if row else Decimal("0")
    finally:
        db.close()


def _debt(customer_id):
    db = SessionLocal()
    try:
        return Decimal(str(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance))
    finally:
        db.close()


def test_a_credit_sale_and_its_return_move_the_ledger_and_the_customer_alike():
    client, headers, branch = _setup()
    customer = client.post("/api/customers", json={
        "name_en": "Ledger Reconcile Co", "name_ar": "عميل المطابقة", "phone": "01000000456",
        "address": "شارع الجمهورية 4", "branch_id": branch, "allow_credit": True, "credit_limit": 100000,
    }, headers=headers["admin"])
    assert customer.status_code in (200, 201), customer.text
    customer_id = customer.json()["id"]

    db = SessionLocal()
    try:
        batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active",
                         MedicineBatch.quantity > 5, MedicineBatch.expiry_date > clock_today(),
                         Medicine.requires_prescription == False).first())  # noqa: E712
        medicine_id = batch.medicine_id
    finally:
        db.close()

    receivable_before, debt_before = _receivable_in_journal(), _debt(customer_id)

    sale = client.post("/api/sales", json={
        "branch_id": branch, "customer_id": customer_id, "payment_method": "credit",
        "items": [{"medicine_id": medicine_id, "quantity": 2, "unit": "box"}],
        "amount_paid": 0, "discount_amount": 0, "tax_rate": 14,
    }, headers=headers["assistant"])
    assert sale.status_code == 200, sale.text
    body = sale.json()
    total = Decimal(str(body["total_amount"]))

    assert _debt(customer_id) - debt_before == total
    assert _receivable_in_journal() - receivable_before == total, "the sale has to reach account 1100 as well"

    ret = client.post(f"/api/sales/{body['id']}/returns",
                      json={"items": [{"sale_item_id": body["items"][0]["id"], "quantity": 1}]},
                      headers=headers["assistant"])
    assert ret.status_code == 200, ret.text
    refund = Decimal(str(ret.json()["refund_amount"]))

    assert debt_before + total - _debt(customer_id) == refund
    assert _receivable_in_journal() - receivable_before == total - refund, \
        "the return has to come off account 1100 by the same amount it came off the customer's balance"
