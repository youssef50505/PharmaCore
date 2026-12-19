"""PostgreSQL restore drill on the LIVE database, through the app's own restore route.

The existing pg_restore_drill.py restores into a FRESH database with pg_restore directly, and the SQLite drill
restores into a clean file. Neither exercises the path a pharmacy actually uses: the owner presses Restore, and
`POST /api/security/restore/{filename}` runs pg_restore --clean against the database the engine is serving.

This drill does exactly that, on a real PostgreSQL, and compares the books before and after:
  1. builds a populated pharmacy through the real API (setup bootstrap, suppliers, opening balances, a purchase
     received and part paid, cash/card/credit sales, an expense),
  2. records the books: the row count of every table, sales / purchases / supplier payments, what suppliers are
     owed and what customers owe, every ledger account balance, the balance sheet and the reconciliation,
  3. takes the snapshot with the app's own button (`POST /api/security/backup`),
  4. writes a sale and an expense AFTER the snapshot, so the live database no longer matches it,
  5. restores in place through `POST /api/security/restore/{filename}` with the exact-name confirmation,
  6. records the books again and requires every number from step 2 to be back, the owner to sign in again, and
     the pre-restore session token to be dead,
  7. --tamper changes one sale on the restored database and requires the comparison to catch it, so a drill that
     passes proves the comparison can fail. Exit 0 only when the difference is caught, 1 when it is missed.

Usage (from backend/), against a database that is already at alembic head:
    DATABASE_URL=postgresql://user:pw@host:5432/pharmacore PHARMACORE_BACKUP_DIR=/tmp/drill-backups \
    python scripts/pg_restore_inplace_drill.py [--tamper] [--base-url http://127.0.0.1:8003]

--base-url drives the drill through a RUNNING engine over HTTP instead of in-process, which is the shape that
matters: pg_restore --clean replaces the database while uvicorn is serving it, and the engine must keep answering
afterwards. Without it the same routes are called in-process through the ASGI app.

pg_restore --clean works in place, so the database user needs no extra privileges. pg_dump/pg_restore must be
installed and the same major version as the server. The drill refuses to run unless DATABASE_URL names a
PostgreSQL database and the schema is at alembic head, so a restore is never compared against a half-built schema.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine, func, inspect, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

OWNER = "owner"
OWNER_PASSWORD = "Drill-owner-pass-2026"


def fail(message: str) -> None:
    print("FAIL", message)
    raise SystemExit(1)


def setup_headers() -> dict:
    """The first-run code this server printed, when it is still waiting for its first account (#1975).

    A fresh database answers /api/setup/bootstrap with 403 setup_token_required, so without this header the drill
    cannot build its pharmacy on a clean database at all - the CI job `postgres-restore-inplace` ran red on exactly
    that. Once an owner exists the code is gone and the header is empty, which is the normal second run.
    """
    try:
        from app.core.database import DATA_DIR

        code = (Path(DATA_DIR) / ".setup_token").read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    return {"X-Setup-Token": code} if code else {}


def check_pg_tools() -> None:
    """pg_dump/pg_restore on PATH before anything is written: the app's backup route answers 500 backup_failed
    without them, and a bare 500 hides why."""
    missing = [tool for tool in ("pg_dump", "pg_restore") if shutil.which(tool) is None]
    if missing:
        fail(f"{', '.join(missing)} not found on PATH: the app's backup and restore routes would answer "
             "500 backup_failed. Install postgresql-client with the same major version as the server, "
             "or put that directory first on PATH (PG_BIN).")


def check_target() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        fail("DATABASE_URL is not set")
    parsed = make_url(url)
    if not parsed.drivername.startswith("postgresql"):
        fail(f"DATABASE_URL must be a PostgreSQL URL, got {parsed.drivername}")
    head = subprocess.run([sys.executable, "-m", "alembic", "current"], cwd=str(BACKEND),
                          capture_output=True, text=True, timeout=180)
    out = (head.stdout or "") + (head.stderr or "")
    if head.returncode != 0 or "(head)" not in out:
        fail("the database is not at alembic head; run `python -m alembic upgrade head` first: " + out.strip()[-300:])
    return url


def build_pharmacy(c) -> str:
    """A populated pharmacy through the real API. The engine is imported after the env is in place."""
    import logging

    from app.core import clock
    from app.core.database import SessionLocal
    from app.main import app
    from app.models import Branch

    logging.disable(logging.CRITICAL)

    fresh = False
    login = c.post("/api/auth/login", json={"username": OWNER, "password": OWNER_PASSWORD})
    if login.status_code != 200:
        fresh = True
        boot = c.post("/api/setup/bootstrap", headers=setup_headers(), json={
            "pharmacy_name_ar": "صيدلية التجربة", "pharmacy_name_en": "In-place Drill Pharmacy",
            "branch_name_ar": "الرئيسي", "branch_name_en": "Main",
            "owner_username": OWNER, "owner_full_name_ar": "المالك", "owner_full_name_en": "Owner",
            "owner_password": OWNER_PASSWORD})
        if boot.status_code != 200:
            fail(f"setup/bootstrap answered {boot.status_code}: {boot.text[:300]}")
        login = c.post("/api/auth/login", json={"username": OWNER, "password": OWNER_PASSWORD})
    if login.status_code != 200:
        fail(f"the owner cannot sign in before the drill: {login.status_code} {login.text[:300]}")
    token = login.json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    db = SessionLocal()
    try:
        branch_id = db.query(Branch.id).first()[0]
    finally:
        db.close()

    def call(method: str, path: str, body=None):
        r = c.request(method, path, json=body, headers=h)
        if r.status_code != 200:
            fail(f"{method} {path} answered {r.status_code}: {r.text[:300]}")
        return r.json()

    def find(path: str, key: str, value: str):
        for row in call("GET", path):
            if str(row.get(key, "")).strip() == value:
                return row["id"]
        return None

    today = clock.today().isoformat()
    expiry = (clock.today() + timedelta(days=400)).isoformat()
    # The drill can run twice against the same database: reuse the rows it made last time instead of failing on the
    # unique barcode, phone and name. Every run still writes its own sale, purchase and expense, so the books it
    # compares are never empty.
    med_id = find("/api/medicines", "barcode", "DRILL-INPLACE-1") or call(
        "POST", "/api/medicines", {"name_en": "Drill Tablets", "name_ar": "أقراص تجريبية",
                                   "barcode": "DRILL-INPLACE-1", "purchase_price": 10, "selling_price": 15,
                                   "initial_quantity": 100, "batch_number": "DRILL-0",
                                   "expiry_date": expiry, "branch_id": branch_id})["id"]
    s1 = find("/api/suppliers", "name_en", "Drill Supplier A") or call(
        "POST", "/api/suppliers", {"name_en": "Drill Supplier A", "name_ar": "مورد تجريبي أ"})["id"]
    c1 = find("/api/customers", "phone", "01011112222") or call(
        "POST", "/api/customers", {"name_en": "Drill Customer", "name_ar": "عميل تجريبي",
                                   "phone": "01011112222", "address": "Ismailia, drill street 1"})["id"]
    if fresh:
        # Only a new pharmacy sets its opening balances: once they are itemised per party the API refuses to
        # overwrite them, and a second run of the drill against the same database must not need that.
        call("PUT", "/api/ledger/opening-balances", {"as_of": today, "cash": 5000, "bank": 0, "inventory": 20000})
        call("POST", "/api/ledger/opening-balances/parties",
             {"as_of": today, "suppliers": [{"id": s1, "amount": 1500}], "customers": [{"id": c1, "amount": 250}]})
    po = call("POST", "/api/purchases", {"supplier_id": s1, "branch_id": branch_id,
                                         "items": [{"medicine_id": med_id, "quantity_ordered": 40, "unit_cost": 12.5}]})
    item = call("GET", "/api/purchases")[0]["items"][0]["id"]
    call("POST", f"/api/purchases/{po['id']}/receive",
         {"items": [{"item_id": item, "quantity_received": 40, "batch_number": "DRILL-1", "expiry_date": expiry}]})
    call("POST", "/api/suppliers/payments", {"supplier_id": s1, "amount": 400, "method": "cash"})
    shift = c.post("/api/shifts/open", headers=h, json={"branch_id": branch_id, "opening_cash": 5000})
    if shift.status_code != 200 and "shift_already_open" not in shift.text:
        fail(f"POST /api/shifts/open answered {shift.status_code}: {shift.text[:300]}")
    card_due = call("GET", f"/api/sales/line-price?medicine_id={med_id}&branch_id={branch_id}&quantity=2")["line_total"]
    for method in ("cash", "cash", "card"):
        paid = card_due if method == "card" else 100000
        call("POST", "/api/sales", {"branch_id": branch_id, "items": [{"medicine_id": med_id, "quantity": 2}],
                                    "payment_method": method, "amount_paid": paid})
    call("POST", "/api/sales", {"branch_id": branch_id, "items": [{"medicine_id": med_id, "quantity": 1}],
                                "payment_method": "credit", "customer_id": c1, "amount_paid": 0})
    call("POST", "/api/finance/expenses", {"branch_id": branch_id, "category": "rent", "description": "drill rent",
                                           "amount": 300, "payment_method": "cash"})
    return token


def figures(url: str) -> dict:
    """The books, read the way the drills and the printed sheets read them."""
    from app.core import clock
    from app.models import Customer, PurchaseOrder, Sale, Supplier, SupplierPayment
    from app.modules.finance import ledger

    eng = create_engine(url, future=True)
    S = sessionmaker(bind=eng)
    db = S()
    try:
        out: dict = {}
        names = sorted(inspect(eng).get_table_names(schema="public"))
        with eng.connect() as conn:
            out["rows"] = {n: conn.execute(text(f'SELECT COUNT(*) FROM "{n}"')).scalar() for n in names}
        D = lambda v: str(Decimal(str(v or 0)).quantize(Decimal("0.01")))  # noqa: E731
        out["sales_count"] = db.query(Sale).count()
        out["sales_total"] = D(db.query(func.sum(Sale.total_amount)).scalar())
        out["purchases_total"] = D(db.query(func.sum(PurchaseOrder.total_amount)).scalar())
        out["supplier_payments_total"] = D(db.query(func.sum(SupplierPayment.amount)).scalar())
        out["suppliers_owed"] = D(db.query(func.sum(Supplier.balance_due)).scalar())
        out["customers_owe"] = D(db.query(func.sum(Customer.debt_balance)).scalar())
        first, last = clock.today() - timedelta(days=700), clock.today() + timedelta(days=1)
        tb = ledger.trial_balance(ledger.journal(db, first, last))
        out["ledger"] = {a["code"]: D(a["balance"]) for a in tb["accounts"]}
        out["ledger_balanced"] = tb["balanced"]
        bs = ledger.balance_sheet(db, clock.today())
        out["balance_sheet"] = {"assets": D(bs["total_assets"]), "liabilities": D(bs["total_liabilities"]),
                                "balanced": bs["balanced"]}
        rec = ledger.reconciliation(db, clock.today())
        out["reconciliation"] = {k: D(rec[k]["difference"]) for k in ("payables", "receivables", "insurance")}
        return out
    finally:
        db.close()
        eng.dispose()


# The restore writes its own audit line into the database it just restored, so this table is the one place where
# the row count is expected to move. It is checked as "grew", never as "identical".
WRITTEN_BY_THE_RESTORE = {"audit_logs"}


def compare(before: dict, after: dict) -> list[str]:
    problems: list[str] = []

    def cmp(label: str, x, y) -> None:
        if x != y:
            problems.append(f"{label}: before {x} after {y}")

    for key in before:
        if key == "rows":
            for table in sorted(set(before["rows"]) | set(after.get("rows", {}))):
                if table in WRITTEN_BY_THE_RESTORE:
                    grew = after.get("rows", {}).get(table, 0) or 0
                    if grew < (before["rows"].get(table) or 0):
                        problems.append(f"rows[{table}]: the restore lost audit rows ({before['rows'].get(table)} -> {grew})")
                    continue
                cmp(f"rows[{table}]", before["rows"].get(table), after.get("rows", {}).get(table))
        else:
            cmp(key, before[key], after.get(key))
    if not after.get("ledger_balanced"):
        problems.append("the restored ledger is not balanced")
    return problems


def api(base_url: str | None):
    """The engine: a running server when --base-url is given, otherwise the same ASGI app in-process."""
    if base_url:
        import httpx
        return httpx.Client(base_url=base_url.rstrip("/"), timeout=120.0)
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def main() -> int:
    tamper = "--tamper" in sys.argv
    base_url = None
    if "--base-url" in sys.argv:
        base_url = sys.argv[sys.argv.index("--base-url") + 1]
    url = check_target()
    check_pg_tools()
    c = api(base_url)
    print("engine:", base_url or "in-process ASGI app")
    token = build_pharmacy(c)
    before = figures(url)
    print(f"books before: {len(before['rows'])} tables, {sum(before['rows'].values())} rows, "
          f"{before['sales_count']} sales, cash {before['ledger'].get('1000', '?')}")

    h = {"Authorization": f"Bearer {token}"}
    r = c.post("/api/security/backup", headers=h)
    if r.status_code != 200:
        fail(f"POST /api/security/backup answered {r.status_code}: {r.text[:300]}")
    snapshot = r.json()["filename"]
    print(f"snapshot taken through the app: {snapshot} ({r.json().get('size_kb')} KB)")

    # Move the live database away from the snapshot, so a restore that does nothing cannot pass.
    branch_id = c.get("/api/branches", headers=h).json()[0]["id"]
    medicine_id = c.get("/api/medicines", headers=h).json()[0]["id"]
    after_snapshot = c.post("/api/sales", headers=h, json={
        "branch_id": branch_id, "items": [{"medicine_id": medicine_id, "quantity": 1}],
        "payment_method": "cash", "amount_paid": 100000})
    if after_snapshot.status_code != 200:
        fail(f"the post-snapshot sale answered {after_snapshot.status_code}: {after_snapshot.text[:300]}")
    drifted = figures(url)
    if drifted["sales_count"] != before["sales_count"] + 1:
        fail(f"the live database did not move after the snapshot: sales {before['sales_count']} -> {drifted['sales_count']}")
    print(f"live database moved after the snapshot: sales {before['sales_count']} -> {drifted['sales_count']}")

    t0 = time.time()
    r = c.post(f"/api/security/restore/{snapshot}", headers=h, json={"confirm": snapshot})
    if r.status_code != 200:
        fail(f"POST /api/security/restore/{snapshot} answered {r.status_code}: {r.text[:400]}")
    body = r.json()
    print(f"restored in place through the app in {time.time() - t0:.1f}s: "
          f"status={body.get('status')} safety={body.get('safety_backup')} schema_upgraded={body.get('schema_upgraded')}")
    if not body.get("safety_backup"):
        fail("the restore did not report the pre-restore safety copy")
    from app.modules.platform.backups import inspect_backup
    from pathlib import Path as _Path
    safety = _Path(os.environ.get("PHARMACORE_BACKUP_DIR", "")) / body["safety_backup"]
    if not safety.is_file():
        fail(f"the safety copy the restore named is not in the backup folder: {safety}")
    info = inspect_backup(safety)
    print(f"safety copy is a real snapshot: {info.get('kind', 'dump')} ok ({safety.name})")

    after = figures(url)
    problems = compare(before, after)

    # The owner signs in again, and the token from before the restore is dead.
    fresh = c.post("/api/auth/login", json={"username": OWNER, "password": OWNER_PASSWORD})
    if fresh.status_code != 200:
        problems.append(f"the owner cannot sign in after the restore ({fresh.status_code})")
    old = c.get("/api/auth/me", headers=h)
    if old.status_code == 200:
        problems.append("the session from before the restore still works after it")

    if tamper:
        # One changed sale must be caught. Exit 0 means the comparison can fail, which is what makes a green run mean something.
        eng = create_engine(url, future=True)
        try:
            with eng.begin() as conn:
                conn.execute(text('UPDATE sales SET total_amount = total_amount + 1 WHERE id = (SELECT MIN(id) FROM sales)'))
        finally:
            eng.dispose()
        caught = compare(before, figures(url))
        print("TAMPER caught differences:", json.dumps(caught[:6], ensure_ascii=False))
        money = [c for c in caught if c.startswith(("sales_total", "sales_count", "ledger", "balance_sheet"))]
        if money:
            print("PASS tamper: the comparison caught the changed sale in the money figures")
            return 0
        print("FAIL tamper: the comparison did not notice a changed sale" + (f" (only: {caught})" if caught else ""))
        return 1

    print(json.dumps({"sales_count": after["sales_count"], "sales_total": after["sales_total"],
                      "ledger_cash": after["ledger"].get("1000"), "ledger_balanced": after["ledger_balanced"],
                      "balance_sheet": after["balance_sheet"], "reconciliation": after["reconciliation"]},
                     indent=1, ensure_ascii=False))
    if problems:
        print(f"RESULT: MISMATCH ({len(problems)} differences)")
        for p in problems:
            print("  -", p)
        return 1
    print("RESULT: the restored database is the snapshot, every number identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
