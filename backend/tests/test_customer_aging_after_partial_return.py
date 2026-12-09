"""The aging report has to age what the customer still owes, not what they owed before the return.

The aging report is how a shop decides who to chase. A credit sale puts its whole value in the current bucket; a return
against that sale has to take the refund out of the same place. If it does not, the shop chases a customer for money they
already brought back, and the buckets stop adding up to the balance on the customer card.
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_aging_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ag.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as clock_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "assistant": ("assistant", "assist123")}
BUCKETS = ("current", "1-30", "31-60", "61-90", "90+")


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


def _aging(client, headers):
    r = client.get("/api/customers/aging", headers=headers["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def _row(body, customer_id):
    for row in body["customers"]:
        if row["customer_id"] == customer_id:
            return row
    return None


def _bucket_sum(row):
    return sum(Decimal(str(row["buckets"][b] or 0)) for b in BUCKETS)


def test_the_aging_bucket_falls_by_the_refund_when_part_of_a_credit_sale_comes_back():
    client, headers, branch = _setup()
    customer = client.post("/api/customers", json={
        "name_en": "Aging Co", "name_ar": "عميل التقادم", "phone": "01000000999",
        "address": "شارع الجمهورية 12", "branch_id": branch, "allow_credit": True, "credit_limit": 100000,
    }, headers=headers["admin"])
    assert customer.status_code in (200, 201), customer.text
    customer_id = customer.json()["id"]

    db = SessionLocal()
    try:
        batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active",
                         MedicineBatch.quantity > 20, MedicineBatch.expiry_date > clock_today(),
                         Medicine.requires_prescription == False).first())  # noqa: E712
        medicine_id = batch.medicine_id
    finally:
        db.close()

    before = _aging(client, headers)
    assert _row(before, customer_id) is None, "a customer who has bought nothing is not on the aging report yet"

    sale = client.post("/api/sales", json={
        "branch_id": branch, "customer_id": customer_id, "payment_method": "credit",
        "items": [{"medicine_id": medicine_id, "quantity": 4, "unit": "box"}],
        "amount_paid": 0, "discount_amount": 0, "tax_rate": 14,
    }, headers=headers["assistant"])
    assert sale.status_code == 200, sale.text
    body = sale.json()
    total = Decimal(str(body["total_amount"]))

    after_sale = _row(_aging(client, headers), customer_id)
    assert after_sale is not None, "a credit sale puts the customer on the aging report"
    assert Decimal(str(after_sale["debt_balance"])) == total
    assert Decimal(str(after_sale["buckets"]["current"])) == total, (
        "an invoice raised today is not yet overdue, so all of it sits in current"
    )
    assert str(after_sale["oldest_invoice"]).startswith(str(clock_today())), (
        "the invoice that put the customer here is today's"
    )

    ret = client.post(f"/api/sales/{body['id']}/returns",
                      json={"items": [{"sale_item_id": body["items"][0]["id"], "quantity": 1}]},
                      headers=headers["assistant"])
    assert ret.status_code == 200, ret.text
    refund = Decimal(str(ret.json()["refund_amount"]))
    assert 0 < refund < total

    after_return = _row(_aging(client, headers), customer_id)
    assert Decimal(str(after_return["debt_balance"])) == total - refund, (
        "the customer owes the invoice minus the refund"
    )
    assert Decimal(str(after_return["buckets"]["current"])) == total - refund, (
        "the current bucket has to fall by the refund, or the shop chases money already brought back"
    )
    assert _bucket_sum(after_return) == Decimal(str(after_return["debt_balance"])), (
        "the buckets have to add up to the balance on the customer card"
    )
    assert Decimal(str(after_return["net_balance"])) == Decimal(str(after_return["debt_balance"]))

    after = _aging(client, headers)
    assert Decimal(str(after["total_outstanding"])) == (
        Decimal(str(before["total_outstanding"])) + total - refund
    ), "the shop's total receivables rose by the invoice and fell by the refund"
