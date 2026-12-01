"""Delivery queue under a busy branch: what the composite index buys.

Builds a scratch SQLite database (temp folder), fills one branch with `--sales` invoices of which only a
handful are open deliveries, then times GET /api/delivery/queue with and without
sales(branch_id, order_type, delivery_status).

    cd backend && python scripts/perf_delivery_queue.py            # 50,000 sales, 200 open deliveries
    cd backend && python scripts/perf_delivery_queue.py --sales 200000 --open 500

The queue is the driver's screen, and it is refreshed after every action, so it runs on the same machine that is
also taking sales. Nothing here is written to a real database: the file lives in a temp folder and is deleted
unless --keep is passed.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

INDEX = "ix_sales_branch_order_type_delivery_status"


def build(sales: int, open_deliveries: int, keep: bool) -> str:
    tmp = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_perf_"))
    db_path = tmp / "delivery_perf.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["PHARMACORE_DEMO_DATA"] = "1"

    from app.core.database import Base, SessionLocal, engine
    from app.models import Customer, DeliveryEvent, DeliveryRemittance, Driver, Sale, SalePayment, User
    from app.modules.platform.seed import seed_database

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        admin = db.query(User).filter(User.username == "admin").first()
        driver = Driver(name="perf driver", phone="01000000000", is_active=True)
        customer = Customer(name_en="Perf customer", name_ar="عميل", phone="01000000001", address="1 Test St")
        db.add_all([driver, customer])
        db.flush()
        bulk = []
        for i in range(sales):
            is_open = i < open_deliveries
            bulk.append(Sale(
                invoice_number=f"P-{i:07d}", branch_id=admin.branch_id, cashier_id=admin.id,
                customer_id=customer.id, subtotal=100.0, total_amount=100.0, amount_paid=100.0,
                payment_method="cash", status="completed",
                order_type="delivery" if is_open else "pickup",
                delivery_status="assigned" if is_open else "",
                driver_id=driver.id if is_open else None,
                cash_at_door=is_open, delivery_collected=0.0,
                customer_name="Perf customer", customer_phone="01000000001", customer_address="1 Test St",
            ))
            if len(bulk) >= 2000:
                db.add_all(bulk)
                db.commit()
                bulk = []
        db.add_all(bulk)
        db.commit()
        ids = [r.id for r in db.query(Sale.id).filter(Sale.order_type == "delivery").all()]
        for sid in ids:
            db.add(SalePayment(sale_id=sid, method="cash", amount=100.0))
            db.add(DeliveryEvent(sale_id=sid, event="assigned", actor_id=admin.id, driver_id=driver.id))
        db.commit()
    finally:
        db.close()
    return str(db_path)


def measure(rounds: int) -> tuple:
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app.core.database import engine
    from app.main import app

    c = TestClient(app)
    token = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    c.get("/api/delivery/queue?branch_id=1", headers=h)  # warm up
    times, counts = [], []
    for _ in range(rounds):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        t0 = time.perf_counter()
        try:
            r = c.get("/api/delivery/queue?branch_id=1", headers=h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        assert r.status_code == 200, r.text
        times.append(time.perf_counter() - t0)
        counts.append(n["v"])
    return statistics.median(times), len(r.json()), counts[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sales", type=int, default=50_000)
    ap.add_argument("--open", dest="open_deliveries", type=int, default=200)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    db_path = build(args.sales, args.open_deliveries, args.keep)
    print(f"scratch database: {db_path} ({args.sales:,} sales, {args.open_deliveries} open deliveries)")

    from sqlalchemy import text

    from app.core.database import engine

    with engine.begin() as conn:
        conn.execute(text(f"DROP INDEX IF EXISTS {INDEX}"))
    before_t, rows, queries = measure(args.rounds)
    with engine.begin() as conn:
        conn.execute(text(f"CREATE INDEX {INDEX} ON sales (branch_id, order_type, delivery_status)"))
    after_t, rows2, _ = measure(args.rounds)
    assert rows == rows2 == args.open_deliveries, (rows, rows2)

    print(f"\n{'':<28}{'before':>12}{'after':>12}")
    print(f"{'queue, median of ' + str(args.rounds):<28}{before_t*1000:>10.0f}ms{after_t*1000:>10.0f}ms")
    print(f"{'queries':<28}{queries:>12}{queries:>12}")
    print(f"{'open orders returned':<28}{rows:>12}{rows:>12}")
    engine.dispose()
    if not args.keep:
        for p in Path(db_path).parent.iterdir():
            p.unlink(missing_ok=True)
        Path(db_path).parent.rmdir()


if __name__ == "__main__":
    main()
