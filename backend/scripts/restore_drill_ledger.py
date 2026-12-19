"""Restore drill on SQLite (what a pharmacy PC runs), with real money flows and the ledger compared.

What it does, on throwaway files only:
  1. builds a populated database through the real API (opening balances per supplier and customer, a purchase received and
     part paid, cash and card sales, a customer credit sale, an expense),
  2. takes a snapshot with the same routine the app uses (consistent_backup) and checks it with inspect_backup,
  3. restores it into a CLEAN instance (a new empty file),
  4. compares the two: the row count of every table, the sums of sales, purchases and supplier payments, every ledger account
     balance (cash 1000 included), the reconciliation and the balance sheet, then runs PRAGMA integrity_check and checks that
     the owner password still verifies on the copy.

Usage (from backend/):  python scripts/restore_drill_ledger.py [--json] [--no-opening] [--tamper]
  --no-opening  skip the opening balances step (shows the reconciliation difference a shop has without it)
  --tamper      change one sale on the restored copy; the drill must then fail (proves the comparison can catch a bad restore)
Exit code 0 only when every compared number is identical. Nothing outside the temp folder is touched."""
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ledger_drill_"))
SRC = TMP / "source.db"
os.environ["DATABASE_URL"] = f"sqlite:///{SRC.as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "0"
OWNER_PASSWORD = "Drill-owner-pass-2026"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, func, inspect, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import verify_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, PurchaseOrder, Sale, Supplier, SupplierPayment, User  # noqa: E402
from app.modules.auth.setup_token import TOKEN_HEADER, ensure_setup_token  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.backups import consistent_backup, inspect_backup  # noqa: E402


def build_source() -> None:
    logging.disable(logging.CRITICAL)  # keep the printed report readable
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    c = TestClient(app)
    # a real first run: the setup wizard endpoint, then the owner logs in (no demo data)
    # The first-run write is guarded by the one-time code the server prints (app/modules/auth/setup_token.py), so the
    # drill presents it exactly as the wizard does. That is the same door a client walks through, not a way around it.
    r = c.post("/api/setup/bootstrap", headers={TOKEN_HEADER: ensure_setup_token() or ""}, json={
        "pharmacy_name_ar": "صيدلية التجربة", "pharmacy_name_en": "Drill Pharmacy", "branch_name_ar": "الرئيسي", "branch_name_en": "Main",
        "owner_username": "owner", "owner_full_name_ar": "المالك", "owner_full_name_en": "Owner", "owner_password": OWNER_PASSWORD})
    assert r.status_code == 200, r.text
    login = c.post("/api/auth/login", json={"username": "owner", "password": OWNER_PASSWORD})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    db = SessionLocal()
    try:
        branch_id = db.query(Branch.id).first()[0]
    finally:
        db.close()

    def call(method, path, body=None):
        r = c.request(method, path, json=body, headers=h)
        assert r.status_code == 200, f"{method} {path}: {r.status_code} {r.text[:300]}"
        return r.json()

    expiry0 = (clock.today() + timedelta(days=400)).isoformat()
    med_id = call("POST", "/api/medicines", {"name_en": "Drill Tablets", "name_ar": "أقراص تجريبية", "barcode": "DRILL0001", "purchase_price": 10,
                                             "selling_price": 15, "initial_quantity": 100, "batch_number": "DRILL-0", "expiry_date": expiry0, "branch_id": branch_id})["id"]
    s1 = call("POST", "/api/suppliers", {"name_en": "Drill Supplier A", "name_ar": "مورد تجريبي أ"})["id"]
    s2 = call("POST", "/api/suppliers", {"name_en": "Drill Supplier B", "name_ar": "مورد تجريبي ب"})["id"]
    c1 = call("POST", "/api/customers", {"name_en": "Drill Customer", "name_ar": "عميل تجريبي", "phone": "01011112222", "address": "Ismailia, drill street 1"})["id"]
    today = clock.today().isoformat()
    # opening balances first, as on the first day: drawer, stock, then per supplier and per customer
    if "--no-opening" not in sys.argv:
        call("PUT", "/api/ledger/opening-balances", {"as_of": today, "cash": 5000, "bank": 0, "inventory": 20000})
        call("POST", "/api/ledger/opening-balances/parties", {"as_of": today, "suppliers": [{"id": s1, "amount": 1500}, {"id": s2, "amount": 400}],
                                                                "customers": [{"id": c1, "amount": 250}]})
    # a purchase received, part paid
    po = call("POST", "/api/purchases", {"supplier_id": s1, "branch_id": branch_id, "items": [{"medicine_id": med_id, "quantity_ordered": 40, "unit_cost": 12.5}]})
    item = call("GET", "/api/purchases")[0]["items"][0]["id"]
    expiry = (clock.today() + timedelta(days=400)).isoformat()
    call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{"item_id": item, "quantity_received": 40, "batch_number": "DRILL-1", "expiry_date": expiry}]})
    call("POST", "/api/suppliers/payments", {"supplier_id": s1, "amount": 400, "method": "cash"})
    call("POST", "/api/shifts/open", {"branch_id": branch_id, "opening_cash": 5000})
    # sales: cash, card, and a credit sale to the customer
    # the card leg pays its own bill: a card payment cannot be above the bill (#1486), and cash still can
    card_due = call("GET", f"/api/sales/line-price?medicine_id={med_id}&branch_id={branch_id}&quantity=2")["line_total"]
    for pm in ("cash", "cash", "card"):
        paid = card_due if pm == "card" else 100000
        call("POST", "/api/sales", {"branch_id": branch_id, "items": [{"medicine_id": med_id, "quantity": 2}], "payment_method": pm, "amount_paid": paid})
    call("POST", "/api/sales", {"branch_id": branch_id, "items": [{"medicine_id": med_id, "quantity": 1}], "payment_method": "credit", "customer_id": c1, "amount_paid": 0})
    call("POST", "/api/finance/expenses", {"branch_id": branch_id, "category": "rent", "description": "drill rent", "amount": 300, "payment_method": "cash"})


def figures(url: str) -> dict:
    eng = create_engine(url, future=True)
    S = sessionmaker(bind=eng)
    db = S()
    try:
        out: dict = {}
        names = sorted(inspect(eng).get_table_names())
        with eng.connect() as conn:
            out["rows"] = {n: conn.execute(text(f'SELECT COUNT(*) FROM "{n}"')).scalar() for n in names}
            out["integrity_check"] = conn.execute(text("PRAGMA integrity_check")).scalar()
        D = lambda v: str(Decimal(str(v or 0)).quantize(Decimal("0.01")))  # noqa: E731
        out["sales_total"] = D(db.query(func.sum(Sale.total_amount)).scalar())
        out["sales_count"] = db.query(Sale).count()
        out["purchases_total"] = D(db.query(func.sum(PurchaseOrder.total_amount)).scalar())
        out["supplier_payments_total"] = D(db.query(func.sum(SupplierPayment.amount)).scalar())
        out["suppliers_owed"] = D(db.query(func.sum(Supplier.balance_due)).scalar())
        out["customers_owe"] = D(db.query(func.sum(Customer.debt_balance)).scalar())
        first, last = clock.today() - timedelta(days=700), clock.today() + timedelta(days=1)
        tb = ledger.trial_balance(ledger.journal(db, first, last))
        out["ledger"] = {a["code"]: D(a["balance"]) for a in tb["accounts"]}
        out["ledger_balanced"] = tb["balanced"]
        bs = ledger.balance_sheet(db, clock.today())
        out["balance_sheet"] = {"assets": D(bs["total_assets"]), "liabilities": D(bs["total_liabilities"]), "balanced": bs["balanced"]}
        rec = ledger.reconciliation(db, clock.today())
        out["reconciliation_differences"] = {k: D(rec[k]["difference"]) for k in ("payables", "receivables", "insurance")}
        owner = db.query(User).filter(User.username == "owner").first()
        out["owner_login_ok"] = bool(owner and verify_password(OWNER_PASSWORD, owner.password_hash))
        return out
    finally:
        db.close()
        eng.dispose()


def main() -> int:
    build_source()
    engine.dispose()
    backup = TMP / "backup.db"
    consistent_backup(SRC, backup)
    info = inspect_backup(backup)
    restored = TMP / "clean_instance" / "restored.db"
    restored.parent.mkdir()
    shutil.copyfile(backup, restored)  # a clean instance: a new file that never held this data
    if "--tamper" in sys.argv:
        with sqlite3.connect(restored) as conn:
            conn.execute("UPDATE sales SET total_amount = total_amount + 1 WHERE id = (SELECT MIN(id) FROM sales)")
    a, b = figures(f"sqlite:///{SRC.as_posix()}"), figures(f"sqlite:///{restored.as_posix()}")
    problems = []

    def cmp(label, x, y):
        if x != y:
            problems.append(f"{label}: source {x} restored {y}")

    for k in a:
        if k == "rows":
            for t in sorted(set(a["rows"]) | set(b["rows"])):
                cmp(f"rows[{t}]", a["rows"].get(t), b["rows"].get(t))
        else:
            cmp(k, a[k], b[k])
    if a["integrity_check"] != "ok" or not b["owner_login_ok"] or not b["ledger_balanced"]:
        problems.append("integrity, login or ledger balance failed on the restored copy")
    if "--json" in sys.argv:
        print(json.dumps({"source": a, "restored": b, "problems": problems}, indent=1, ensure_ascii=False))
    else:
        print(f"backup check: {info.get('kind', 'sqlite')} ok; tables compared: {len(a['rows'])}, rows in source: {sum(a['rows'].values())}")
        for k in ("sales_count", "sales_total", "purchases_total", "supplier_payments_total", "suppliers_owed", "customers_owe"):
            print(f"{k:26} source {a[k]:>12}  restored {b[k]:>12}")
        print("ledger account balances (source | restored):")
        for code in sorted(a["ledger"]):
            print(f"  {code:6} {a['ledger'][code]:>12} | {b['ledger'].get(code):>12}")
        print("balance sheet:", a["balance_sheet"], "|", b["balance_sheet"])
        print("reconciliation differences:", a["reconciliation_differences"], "|", b["reconciliation_differences"])
        print("integrity_check:", a["integrity_check"], "|", b["integrity_check"], " owner login on copy:", b["owner_login_ok"])
        print("RESULT:", "IDENTICAL" if not problems else "MISMATCH")
        for p in problems:
            print("  -", p)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
