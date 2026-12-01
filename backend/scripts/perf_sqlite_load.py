"""Repeatable load benchmark for the desktop (SQLite) engine. Self contained: builds its own scratch database.

Usage (from backend/):
    python scripts/perf_sqlite_load.py                       # defaults: 100k medicines, 1M sale items
    python scripts/perf_sqlite_load.py --meds 20000 --sale-items 200000 --pos-threads 4 --pos-sales 25
    python scripts/perf_sqlite_load.py --keep                # keep the scratch folder (path is printed)

What it measures, in order:
  1. bulk build time and database size (SQLAlchemy Core executemany, one transaction per table),
  2. the heavy read endpoints through an in-process TestClient (best of --runs),
  3. POS contention: --pos-threads cashiers each create --pos-sales sales through POST /api/sales while a
     background writer keeps writing (stock movements through the ORM), reported as sales per second and
     p50/p95/max latency plus the number of non-200 answers (database is locked, etc.).
The scratch database lives in a temp folder and is deleted at the end. It never touches backend/data.
"""
import argparse
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--meds", type=int, default=100_000)
ap.add_argument("--sale-items", type=int, default=1_000_000)
ap.add_argument("--runs", type=int, default=2)
ap.add_argument("--pos-threads", type=int, default=4)
ap.add_argument("--pos-sales", type=int, default=25)
ap.add_argument("--keep", action="store_true")
args = ap.parse_args()

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_load_"))
# The demo seed is opt-in since the first-run wizard shipped; this scratch database wants it (branches,
# the admin login for the endpoint pass, the POS cashiers). Without it seeding is a no-op and the bulk
# insert dies on the empty branches list.
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["PHARMACORE_DATA_DIR"] = str(TMP)
os.environ["PHARMACORE_BACKUP_DIR"] = str(TMP / "backups")
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'load.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import insert, text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, SaleItem, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def chunks(rows, n=20_000):
    buf = []
    for r in rows:
        buf.append(r)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


def bulk(table, rows):
    with engine.begin() as conn:
        for part in chunks(rows):
            conn.execute(insert(table), part)


t0 = time.perf_counter()
Base.metadata.create_all(bind=engine)
with SessionLocal() as db:
    seed_database(db)
with engine.connect() as conn:
    branches = [r[0] for r in conn.execute(text("SELECT id FROM branches ORDER BY id LIMIT 2"))]
    users = [r[0] for r in conn.execute(text("SELECT id FROM users ORDER BY id LIMIT 6"))]
    first_med = conn.execute(text("SELECT COALESCE(MAX(id),0) FROM medicines")).scalar()
now = datetime.now()
today = date.today()
M = args.meds
bulk(Medicine.__table__, ({
    "name_en": f"Perf Med {g}", "name_ar": f"دواء {g}", "active_ingredient": f"ingredient {g % 500}",
    "barcode": f"PERF{g:09d}", "category": f"Cat{g % 40}", "purchase_price": 5 + g % 50, "selling_price": 8 + g % 80,
    "min_stock": 15, "strips_per_box": 1, "tablets_per_strip": 10, "is_active": True,
    "created_at": now, "updated_at": now} for g in range(1, M + 1)))
mid0 = first_med + 1
bulk(MedicineBatch.__table__, ({
    "medicine_id": mid0 + g, "branch_id": b, "batch_number": f"B{g}-{b}",
    "expiry_date": today + timedelta(days=(g * 7 + b * 13) % 900 - 100), "quantity": 40 + (g * 3 + b) % 200,
    "loose_units": 0, "initial_quantity": 240, "purchase_price": 5 + g % 50, "status": "active", "created_at": now}
    for g in range(M) for b in branches))
n_sales = max(1, args.sale_items // 5)  # about 5 lines per basket
n_cust = max(1000, M // 5)
bulk(Customer.__table__, ({
    "name_en": f"Perf Customer {g}", "name_ar": f"عميل {g}", "phone": f"01{g:09d}", "address": f"شارع {g % 900}",
    "loyalty_points": 0, "debt_balance": 0, "is_active": True, "created_at": now} for g in range(1, n_cust + 1)))
bulk(Sale.__table__, ({
    "invoice_number": f"PERF-{g}", "branch_id": branches[g % len(branches)], "cashier_id": users[g % len(users)],
    "subtotal": 100 + g % 200, "total_amount": 100 + g % 200, "total_cost": 60 + g % 120, "amount_paid": 100 + g % 200,
    "customer_id": (g % n_cust) + 1 if g % 3 == 0 else None,
    "payment_method": "card" if g % 5 == 0 else "cash", "status": "refunded" if g % 97 == 0 else "completed",
    "created_at": now - timedelta(seconds=int(g * 365 * 86400 / n_sales))} for g in range(1, n_sales + 1)))
bulk(SaleItem.__table__, ({
    "sale_id": s, "medicine_id": mid0 + (s * 37 + k * 1009) % M, "medicine_name_en": "Perf Med", "medicine_name_ar": "دواء",
    "batch_number": "", "quantity": 1 + s % 3, "unit": "box", "unit_price": 25 + s % 60, "unit_cost": 15 + s % 40,
    "discount_amount": 0, "line_total": (25 + s % 60) * (1 + s % 3)} for s in range(1, n_sales + 1) for k in range(5)))
# one stock movement per sale line (reference SALE) plus a REFUND movement for every refunded sale
bulk(StockMovement.__table__, ({
    "medicine_id": mid0 + (s * 37 + k * 1009) % M, "branch_id": branches[s % len(branches)], "movement_type": "sale",
    "quantity_change": -(1 + s % 3), "reference_type": "SALE", "reference_id": s,
    "created_at": now - timedelta(seconds=int(s * 365 * 86400 / n_sales))} for s in range(1, n_sales + 1) for k in range(5)))
bulk(StockMovement.__table__, ({
    "medicine_id": mid0 + s % M, "branch_id": branches[s % len(branches)], "movement_type": "refund", "quantity_change": 1,
    "reference_type": "REFUND", "reference_id": s,
    "created_at": now - timedelta(seconds=int(s * 365 * 86400 / n_sales))} for s in range(97, n_sales + 1, 97)))
with engine.begin() as conn:
    conn.execute(text("ANALYZE"))
    conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
build = time.perf_counter() - t0
size_mb = sum(p.stat().st_size for p in TMP.glob("load.db*")) / 1e6
print(f"engine=sqlite medicines={M:,} batches={M * len(branches):,} sales={n_sales:,} sale_items={n_sales * 5:,} stock_movements={n_sales * 5 + n_sales // 97:,} customers={n_cust:,}")
print(f"build {build:.0f}s, database {size_mb:.0f} MB\n")

logging.disable(logging.INFO)
c = TestClient(app)
r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {r.json()['access_token']}"}
opened = c.post("/api/shifts/open", headers=h, json={"branch_id": branches[0], "opening_cash": 0})
if opened.status_code != 200:
    raise SystemExit(f"could not open the benchmark drawer: {opened.status_code} {opened.text}")
paths = [
    "/api/dashboard/summary", "/api/kpi/owner", "/api/kpi/owner-digest", "/api/finance/summary",
    "/api/finance/daily-closing", "/api/reports/profit-loss", "/api/reports/product-movement",
    "/api/reports/analytics", "/api/reports/employee-sales", "/api/reports/branch-comparison",
    "/api/reports/expiry-by-branch", "/api/expirations", "/api/medicines?limit=100", "/api/medicines?search=para",
    "/api/sales", "/api/security/audit-logs", "/api/customers?limit=50", f"/api/medicines/{mid0 + 5}/history",
    "/api/finance/summary?period=year",
]
print(f"{'endpoint':42} {'status':>6} {'best s':>8} {'worst s':>8} {'KB':>7}")
for p in paths:
    ts = []
    for _ in range(args.runs):
        t = time.perf_counter()
        try:
            resp = c.get(p, headers=h)
        except Exception as exc:  # a crash at this scale is a finding, keep going
            print(f"{p:42} {'CRASH':>6} {type(exc).__name__}: {str(exc)[:70]}")
            break
        ts.append(time.perf_counter() - t)
    else:
        print(f"{p:42} {resp.status_code:>6} {min(ts):8.3f} {max(ts):8.3f} {len(resp.content) / 1024:7.0f}")

# ---- POS contention ----
lat, bad = [], []
lock = threading.Lock()
stop = threading.Event()


def cashier(n):
    cl = TestClient(app)
    for i in range(args.pos_sales):
        g = (n * 7919 + i * 104729) % M
        while (g * 7 + branches[0] * 13) % 900 < 130:  # pick a medicine whose branch-0 batch is not expired
            g = (g + 1) % M
        mid = mid0 + g
        t = time.perf_counter()
        resp = cl.post("/api/sales", headers=h, json={
            "branch_id": branches[0], "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 100000})
        d = time.perf_counter() - t
        with lock:
            lat.append(d)
            if resp.status_code != 200:
                bad.append((resp.status_code, resp.text[:120]))


def background_writer():
    k = 0
    while not stop.is_set():
        with SessionLocal() as db:
            db.add(StockMovement(medicine_id=mid0, branch_id=branches[0], movement_type="adjust", quantity_change=0,
                                 reason="bench"))
            db.commit()
        k += 1
        time.sleep(0.01)


bw = threading.Thread(target=background_writer, daemon=True)
bw.start()
ths = [threading.Thread(target=cashier, args=(n,)) for n in range(args.pos_threads)]
t = time.perf_counter()
for th in ths:
    th.start()
for th in ths:
    th.join()
wall = time.perf_counter() - t
stop.set()
bw.join()
lat.sort()
p95 = lat[int(len(lat) * 0.95) - 1] if lat else 0
print(f"\nPOS contention: {args.pos_threads} cashiers x {args.pos_sales} sales + 1 background writer, {len(lat)} sales in {wall:.1f}s")
print(f"  {len(lat) / wall:.1f} sales/s, p50 {statistics.median(lat) * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms, non-200: {len(bad)}")
for b in bad[:3]:
    print("  ", b)

if args.keep:
    print("kept", TMP)
else:
    engine.dispose()
    shutil.rmtree(TMP, ignore_errors=True)
