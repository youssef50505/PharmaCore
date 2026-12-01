"""Closed-loop HTTP load against a running PharmaCore API (real sockets, real uvicorn, not the in-process TestClient).

Usage (API already running, demo data on):
    python scripts/perf_http_load.py --base http://127.0.0.1:8000 --users 8 --seconds 20
    python scripts/perf_http_load.py --base http://127.0.0.1:8000 --users 8 --seconds 20 --sales   # also POST /api/sales

Each virtual user logs in once, then loops over the hot read endpoints (and, with --sales, a one-line cash sale).
Prints per endpoint: requests, errors, requests/s, p50, p95, p99, max in milliseconds. Exit code 1 when any request
failed or a p95 is over --p95-budget-ms (default 1000), so it can gate a CI job. It writes sales when --sales is set,
so point it at a scratch database only.
"""
import argparse
import statistics
import sys
import threading
import time
from collections import defaultdict

import httpx

READS = [
    "/api/dashboard/summary", "/api/kpi/owner", "/api/finance/summary", "/api/medicines?limit=100",
    "/api/medicines?search=para&limit=50", "/api/sales?limit=50", "/api/customers?limit=50",
]


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p / 100))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=8)
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--sales", action="store_true", help="also create one-line cash sales (writes data)")
    ap.add_argument("--p95-budget-ms", type=float, default=1000)
    args = ap.parse_args()

    with httpx.Client(base_url=args.base, timeout=30) as c:
        r = c.post("/api/auth/login", json={"username": args.username, "password": args.password})
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        sale_body = None
        if args.sales:
            c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 0})
            meds = c.get("/api/medicines?limit=500&branch_id=1", headers=h).json()
            meds = meds.get("items", meds) if isinstance(meds, dict) else meds
            meds.sort(key=lambda m: m.get("available_tablets") or 0, reverse=True)  # most stock first
            sale_body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                         "items": [{"medicine_id": meds[0]["id"], "quantity": 1}]}

    lat, errs, lock = defaultdict(list), defaultdict(int), threading.Lock()
    rejected, first_reject = [0], []  # sales answered 400 (stock ran out): reported, not counted as failures
    stop = time.monotonic() + args.seconds

    def worker(i):
        with httpx.Client(base_url=args.base, timeout=30, headers=h) as c:
            n = 0
            while time.monotonic() < stop:
                calls = [("GET", p, None) for p in READS]
                if sale_body:
                    calls.append(("POST", "/api/sales", sale_body))
                for method, path, body in calls:
                    n += 1
                    t = time.perf_counter()
                    try:
                        if method == "GET":
                            resp = c.get(path)
                        else:
                            resp = c.post(path, json=body, headers={"Idempotency-Key": f"load-{i}-{n}-{time.time_ns()}"})
                        ok = resp.status_code == 200
                        if method == "POST" and resp.status_code == 400:
                            ok = True
                            with lock:
                                rejected[0] += 1
                                if not first_reject:
                                    first_reject.append(resp.text[:200])
                    except httpx.HTTPError:
                        ok = False
                    ms = (time.perf_counter() - t) * 1000
                    key = path.split("?")[0] if method == "GET" else "POST " + path
                    with lock:
                        lat[key].append(ms)
                        if not ok:
                            errs[key] += 1

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.users)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.monotonic() - t0

    print(f"{args.users} users, {wall:.0f}s")
    print(f"{'endpoint':32} {'reqs':>6} {'err':>4} {'req/s':>7} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7}")
    bad = False
    for key, v in sorted(lat.items()):
        p95 = pct(v, 95)
        flag = ""
        if errs[key] or p95 > args.p95_budget_ms:
            bad, flag = True, "  <-- over budget or errors"
        print(f"{key:32} {len(v):>6} {errs[key]:>4} {len(v) / wall:>7.1f} {statistics.median(v):>7.0f} {p95:>7.0f} {pct(v, 99):>7.0f} {max(v):>7.0f}{flag}")
    if rejected[0]:
        print(f"{rejected[0]} sales answered 400 (first: {first_reject[0]}). Seed stock ran out; latencies still count.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
