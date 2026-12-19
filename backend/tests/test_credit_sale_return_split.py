"""A return on a credit sale cancels debt; it does not hand back cash the customer never paid.

The till books a credit sale against the customer's balance, so goods coming back off that invoice have to reduce
what the customer owes by exactly the refund, and put nothing in the drawer. The cash part of such a return is only
what the customer had already paid (a down payment, or a debt payment that settled part of it), and that is what
`credit_return_cash_part` reads. This file checks the two sides against each other end to end.
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_creditret_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.clock import today as clock_today  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "assistant": ("assistant", "assist123")}


class CreditSaleReturnTests:
    pass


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


def _a_customer(client, headers, branch):
    r = client.post("/api/customers", json={"name_en": "Credit Return Co", "name_ar": "عميل مرتجع",
                                            "phone": "01000000123", "address": "شارع الجمهورية 4", "branch_id": branch,
                                            "allow_credit": True, "credit_limit": 100000}, headers=headers["admin"])
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _medicine_ids(branch):
    db = SessionLocal()
    try:
        rows = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active",
                        MedicineBatch.quantity > 5, MedicineBatch.expiry_date > clock_today(),
                        Medicine.requires_prescription == False).limit(2).all())  # noqa: E712
        return [b.medicine_id for b in rows]
    finally:
        db.close()


def _debt(customer_id):
    db = SessionLocal()
    try:
        return Decimal(str(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance))
    finally:
        db.close()


def test_a_return_on_a_credit_sale_cancels_debt_and_puts_nothing_in_the_drawer():
    client, headers, branch = _setup()
    customer_id = _a_customer(client, headers, branch)
    ids = _medicine_ids(branch)
    assert len(ids) == 2, "the seed has to leave two sellable medicines in this branch"
    sale = client.post("/api/sales", json={
        "branch_id": branch, "customer_id": customer_id, "payment_method": "credit",
        "items": [{"medicine_id": ids[0], "quantity": 2, "unit": "box"}],
        "amount_paid": 0, "discount_amount": 0, "tax_rate": 14,
    }, headers=headers["assistant"])
    assert sale.status_code == 200, sale.text
    body = sale.json()
    owed = Decimal(str(body["total_amount"]))
    assert _debt(customer_id) == owed

    before = client.get(f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={branch}",
                        headers=headers["admin"]).json()
    item = body["items"][0]
    ret = client.post(f"/api/sales/{body['id']}/returns",
                      json={"items": [{"sale_item_id": item["id"], "quantity": 1}]}, headers=headers["assistant"])
    assert ret.status_code == 200, ret.text
    refund = Decimal(str(ret.json()["refund_amount"]))

    assert _debt(customer_id) == owed - refund, "the debt has to fall by exactly the refund"
    after = client.get(f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={branch}",
                       headers=headers["admin"]).json()
    assert Decimal(str(after["returns"]["cash"])) == Decimal(str(before["returns"]["cash"])), \
        "a credit return pays no cash out of the drawer"
