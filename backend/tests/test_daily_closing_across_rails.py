"""The day's closing has to add up to the day: three rails in, two refunds out, one of them in cash.

The closing is the screen a pharmacist signs off at the end of a shift. It has to show what came in by each rail, what
went back out, and how much of the money returned was cash the drawer actually lost. This makes one sale on cash, one on
card and one on credit, returns one box on the cash sale and one on the credit sale, and then checks the closing against
the arithmetic rather than against itself.
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_daytotal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as clock_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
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


def _closing(client, headers, branch):
    r = client.get(f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={branch}",
                   headers=headers["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def _amount(body, method):
    for row in body.get("by_method") or []:
        if row["method"] == method:
            return Decimal(str(row["amount"]))
    return Decimal("0")


def test_the_closing_adds_up_the_day_across_cash_card_and_credit_with_a_return_on_each_side():
    client, headers, branch = _setup()
    customer = client.post("/api/customers", json={
        "name_en": "Day Total Co", "name_ar": "عميل اليومية", "phone": "01000000888",
        "address": "شارع الجمهورية 11", "branch_id": branch, "allow_credit": True, "credit_limit": 100000,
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
        unit_price = Decimal(str(db.query(Medicine).filter(Medicine.id == medicine_id).first().selling_price))
    finally:
        db.close()
    # a cash or card sale has to name the amount tendered, so the test needs the total before it builds the sale
    tendered = (unit_price * 2 * Decimal("1.14")).quantize(Decimal("0.01"))

    before = _closing(client, headers, branch)

    sales = {}
    for method in ("cash", "card", "credit"):
        sale = client.post("/api/sales", json={
            "branch_id": branch, "customer_id": customer_id if method == "credit" else None,
            "payment_method": method,
            "items": [{"medicine_id": medicine_id, "quantity": 2, "unit": "box"}],
            "amount_paid": 0 if method == "credit" else float(tendered),
            "discount_amount": 0, "tax_rate": 14,
        }, headers=headers["assistant"])
        assert sale.status_code == 200, f"the {method} sale was refused: {sale.text}"
        sales[method] = sale.json()

    billed = sum(Decimal(str(s["total_amount"])) for s in sales.values())
    assert billed == tendered * 3, f"three sales of {tendered} bill {billed}"

    refunds = {}
    for method in ("cash", "credit"):
        body = sales[method]
        ret = client.post(f"/api/sales/{body['id']}/returns",
                          json={"items": [{"sale_item_id": body["items"][0]["id"], "quantity": 1}]},
                          headers=headers["assistant"])
        assert ret.status_code == 200, ret.text
        refunds[method] = Decimal(str(ret.json()["refund_amount"]))
    assert refunds["cash"] > 0 and refunds["credit"] == refunds["cash"], (
        f"one box off a cash sale and one off a credit sale are the same goods: {refunds}"
    )

    after = _closing(client, headers, branch)
    day_sales, day_returns = after["sales"], after["returns"]
    before_sales = before["sales"]

    assert day_sales["invoices"] - before_sales["invoices"] == 3, "three sales were rung up"
    assert Decimal(str(day_sales["gross"])) - Decimal(str(before_sales["gross"])) == billed, (
        "the day's gross rose by exactly what the three sales billed"
    )
    for method in ("cash", "card", "credit"):
        assert _amount(day_sales, method) - _amount(before_sales, method) == tendered, (
            f"the {method} rail rose by the one sale made on it"
        )

    assert Decimal(str(day_returns["total"])) == refunds["cash"] + refunds["credit"], (
        "the day's returns total is the two refunds"
    )
    assert Decimal(str(day_returns["cash"])) == refunds["cash"], (
        "only the return on the cash sale took money out of the drawer"
    )
    assert Decimal(str(day_returns["debt_cancelled"])) == refunds["credit"], (
        "the return on the credit sale cancelled debt instead"
    )
    assert _amount(day_returns, "cash") == refunds["cash"], "the cash refund shows on the cash rail"
    assert _amount(day_returns, "credit") == 0, (
        "a credit return pays nothing out, so it belongs on no payout rail"
    )
