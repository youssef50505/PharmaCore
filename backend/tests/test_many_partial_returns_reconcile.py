"""Three partial returns on one credit invoice have to add up to the invoice, not to more than it.

A customer brings back part of an invoice today, another part next week, and a third line the week after. Nobody adds
those three refunds up by hand, so if the returns disagree with the invoice the only trace is a balance that is quietly
wrong. This walks that sequence and checks the arithmetic a shop owner would check: what came back, plus what is still
owed, is exactly what was billed - and the journal says the same as the customer card at every step.
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_manyreturns_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as clock_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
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


def _debt(customer_id):
    db = SessionLocal()
    try:
        return Decimal(str(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance))
    finally:
        db.close()


def _receivable_in_journal():
    db = SessionLocal()
    try:
        first = clock_today().replace(day=1)
        rows = ledger.trial_balance(ledger.journal(db, first, clock_today()))["accounts"]
        row = next((r for r in rows if r["code"] == "1100"), None)
        return Decimal(str(row["balance"])) if row else Decimal("0")
    finally:
        db.close()


def test_three_partial_returns_plus_the_remaining_debt_equal_the_invoice():
    client, headers, branch = _setup()
    customer = client.post("/api/customers", json={
        "name_en": "Multi Return Co", "name_ar": "عميل المرتجعات", "phone": "01000000777",
        "address": "شارع الجمهورية 9", "branch_id": branch, "allow_credit": True, "credit_limit": 100000,
    }, headers=headers["admin"])
    assert customer.status_code in (200, 201), customer.text
    customer_id = customer.json()["id"]

    db = SessionLocal()
    try:
        rows = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active",
                        MedicineBatch.quantity > 20, MedicineBatch.expiry_date > clock_today(),
                        Medicine.requires_prescription == False).limit(2).all())  # noqa: E712
        medicine_ids = [b.medicine_id for b in rows]
    finally:
        db.close()
    assert len(medicine_ids) == 2, "the seed has to leave two sellable medicines in this branch"

    sale = client.post("/api/sales", json={
        "branch_id": branch, "customer_id": customer_id, "payment_method": "credit",
        "items": [{"medicine_id": medicine_ids[0], "quantity": 4, "unit": "box"},
                  {"medicine_id": medicine_ids[1], "quantity": 6, "unit": "box"}],
        "amount_paid": 0, "discount_amount": 0, "tax_rate": 14,
    }, headers=headers["assistant"])
    assert sale.status_code == 200, sale.text
    body = sale.json()
    total = Decimal(str(body["total_amount"]))
    assert total > 0, "a credit sale of six boxes cannot total nothing"
    lines = body["items"]
    assert _debt(customer_id) == total, "the whole invoice lands on the customer's balance"
    assert _receivable_in_journal() == total, "and the same figure lands on 1100"

    refunded = Decimal("0")
    plan = [(lines[0]["id"], 1), (lines[0]["id"], 1), (lines[1]["id"], 2)]
    for number, (sale_item_id, quantity) in enumerate(plan, start=1):
        preview = client.post(f"/api/sales/{body['id']}/return-preview",
                              json={"items": [{"sale_item_id": sale_item_id, "quantity": quantity}]},
                              headers=headers["assistant"])
        assert preview.status_code == 200, preview.text
        quoted = Decimal(str(preview.json()["refund_amount"]))

        ret = client.post(f"/api/sales/{body['id']}/returns",
                          json={"items": [{"sale_item_id": sale_item_id, "quantity": quantity}]},
                          headers=headers["assistant"])
        assert ret.status_code == 200, ret.text
        refund = Decimal(str(ret.json()["refund_amount"]))
        assert refund == quoted, f"return {number} paid {refund} after quoting {quoted}"

        refunded += refund
        assert _debt(customer_id) == total - refunded, (
            f"after return {number} the customer owes {_debt(customer_id)}, "
            f"and the invoice says {total - refunded}"
        )
        assert _receivable_in_journal() == _debt(customer_id), (
            f"after return {number} the journal holds {_receivable_in_journal()} "
            f"against a customer card of {_debt(customer_id)}"
        )

    assert refunded < total, "the three returns are meant to be partial"
    assert refunded + _debt(customer_id) == total, "what came back plus what is owed is the invoice"

    closing = client.get(f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={branch}",
                         headers=headers["admin"]).json()
    returns = closing["returns"]
    assert Decimal(str(returns["total"])) == refunded, "the day's returns total is the sum of the three refunds"
    assert Decimal(str(returns["cash"])) == 0, "a credit return pays no cash out of the drawer"
    assert Decimal(str(returns["debt_cancelled"])) == refunded, "all three refunds cancelled debt"
