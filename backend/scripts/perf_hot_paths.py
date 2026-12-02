"""Hot-path load on a running PharmaCore API: the cashier's barcode lookup and concurrent logins.

The two platform paths a busy pharmacy feels first: every scanned item hits
GET /api/medicines/barcode/{barcode}, and shift starts / terminal swaps hit POST /api/auth/login.
This hammers both at once (a scan storm plus a login storm) and prints per-endpoint requests,
errors, rps and p50/p95/p99/max, so pool exhaustion (#779 class) and 500s show up as numbers,
not anecdotes.

Usage (engine running on PostgreSQL with demo data + perf_seed.sql loaded, scratch DB only):
    python scripts/perf_hot_paths.py --base http://127.0.0.1:8000 --scan-users 12 --login-users 8 --seconds 60

Exit code 1 when any request 5xx'd / errored, or a p95 breaches its budget
(--barcode-p95-ms, --login-p95-ms), so a CI job can gate on it.
"""
import argparse
import random
import threading
import time
from collections import defaultdict

import httpx


def pct(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p / 100))] if s else 0.0


def oversell(args, headers) -> int:
    """Race N terminals buying the same boxes of one medicine; then audit the stock ledger.

    Proves on live PostgreSQL what SQLite cannot: the FOR UPDATE batch row locks refuse
    oversell. A run is correct when (a) no request 5xx'd, (b) at most stock//boxes sales
    succeeded, and (c) the stock delta equals exactly the boxes the successful sales took.
    perf_seed gives every medicine 1 strip x 10 tablets per box, so one box is 10 tablets.
    """
    per_box_tablets = 10
    want_tablets = args.oversell_boxes * per_box_tablets

    def lookup(c):
        r = c.get(f"/api/medicines/barcode/{args.barcode}", params={"branch_id": 1})
        r.raise_for_status()
        return r.json()

    results = {"ok": 0, "refused": 0, "bad": 0}
    codes = defaultdict(int)
    lock = threading.Lock()

    def buyer(i):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": args.medicine_id, "quantity": args.oversell_boxes}]}
        with httpx.Client(base_url=args.base, timeout=60, headers=headers) as c:
            try:
                r = c.post("/api/sales", json=body)
                with lock:
                    codes[r.status_code] += 1
                    if r.status_code == 200:
                        results["ok"] += 1
                    elif r.status_code == 400:
                        results["refused"] += 1
                    else:
                        results["bad"] += 1
            except Exception:
                with lock:
                    codes[999] += 1
                    results["bad"] += 1

    with httpx.Client(base_url=args.base, timeout=30, headers=headers) as c:
        c.post("/api/shifts/open", headers=headers, json={"branch_id": 1, "opening_cash": 0})  # already open: fine
        med = lookup(c)
        args.medicine_id = med["id"]
        before = med.get("available_tablets") or 0
    threads = [threading.Thread(target=buyer, args=(i,)) for i in range(args.oversell_terminals)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with httpx.Client(base_url=args.base, timeout=30, headers=headers) as c:
        after = lookup(c).get("available_tablets") or 0

    sold_tablets = before - after
    expected_sold = results["ok"] * want_tablets
    max_ok = args.stock // args.oversell_boxes
    print(f"oversell probe: {args.oversell_terminals} terminals x {args.oversell_boxes} boxes against {args.stock} boxes in stock")
    print(f"  stock before {before} tablets, after {after} tablets, delta {sold_tablets}")
    print(f"  sales succeeded {results['ok']} (max possible {max_ok}), refused {results['refused']}, 5xx/errors {results['bad']}")
    print(f"  status codes: {dict(sorted(codes.items()))}")
    problems = []
    if results["bad"]:
        problems.append(f"{results['bad']} requests 5xx'd or errored")
    if results["ok"] > max_ok:
        problems.append(f"OVERSELL: {results['ok']} sales succeeded against stock for {max_ok}")
    if after < 0:
        problems.append(f"stock went negative: {after}")
    if sold_tablets != expected_sold:
        problems.append(f"ledger mismatch: stock delta {sold_tablets} != successful sales {expected_sold}")
    if problems:
        for p in problems:
            print("  DEFECT:", p)
        return 1
    print("  exact-stock accounting holds: every box a sale took is gone from the shelf, no more, no less")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--scan-users", type=int, default=12, help="parallel terminals scanning barcodes")
    ap.add_argument("--login-users", type=int, default=8, help="parallel workers logging in nonstop")
    ap.add_argument("--search-users", type=int, default=0, help="parallel workers running /api/medicines?search= text searches")
    ap.add_argument("--search-p95-ms", type=float, default=1000)
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--meds", type=int, default=5000, help="PERF barcode range loaded by perf_seed.sql")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--barcode-p95-ms", type=float, default=500)
    ap.add_argument("--login-p95-ms", type=float, default=3000)
    # Concurrent-checkout oversell probe: --oversell-terminals N terminals race to buy
    # --oversell-boxes boxes of --medicine-id whose stock was set to --stock boxes.
    ap.add_argument("--barcode", default="", help="barcode of the oversell-probe medicine (stock reset by the caller)")
    ap.add_argument("--oversell-terminals", type=int, default=0)
    ap.add_argument("--oversell-boxes", type=int, default=2)
    ap.add_argument("--stock", type=int, default=25, help="boxes the medicine was stocked to before the run")
    args = ap.parse_args()

    with httpx.Client(base_url=args.base, timeout=30) as c:
        r = c.post("/api/auth/login", json={"username": args.username, "password": args.password})
        r.raise_for_status()
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    if args.oversell_terminals:
        return oversell(args, headers)

    lat, errs, codes = defaultdict(list), defaultdict(int), defaultdict(lambda: defaultdict(int))
    lock = threading.Lock()
    stop = time.monotonic() + args.seconds

    def record(name, ms, status):
        with lock:
            lat[name].append(ms)
            codes[name][status] += 1
            if status >= 500:
                errs[name] += 1

    def scan_worker(i):
        rnd = random.Random(i)
        with httpx.Client(base_url=args.base, timeout=30, headers=headers) as c:
            n = 0
            while time.monotonic() < stop:
                n += 1
                if n % 10 == 0:  # 1 in 10 scans is a miss: an unregistered or misread code
                    bc = "NOPE" + str(rnd.randrange(10 ** 6))
                else:
                    bc = "PERF" + str(rnd.randrange(1, args.meds + 1)).zfill(9)
                t = time.perf_counter()
                try:
                    r = c.get(f"/api/medicines/barcode/{bc}")
                    record("barcode", (time.perf_counter() - t) * 1000, r.status_code)
                except Exception:
                    record("barcode", (time.perf_counter() - t) * 1000, 999)

    def search_worker(i):
        rnd = random.Random(1000 + i)
        terms = ["Perf Med 1", "perf med 4", "ingredient 12", "PERF000012", "cat7", "no such thing"]
        with httpx.Client(base_url=args.base, timeout=30, headers=headers) as c:
            while time.monotonic() < stop:
                term = terms[rnd.randrange(len(terms))]
                t = time.perf_counter()
                try:
                    r = c.get("/api/medicines", params={"search": term, "limit": 50})
                    record("search", (time.perf_counter() - t) * 1000, r.status_code)
                except Exception:
                    record("search", (time.perf_counter() - t) * 1000, 999)

    def login_worker(i):
        with httpx.Client(base_url=args.base, timeout=30) as c:
            while time.monotonic() < stop:
                t = time.perf_counter()
                try:
                    r = c.post("/api/auth/login", json={"username": args.username, "password": args.password})
                    record("login", (time.perf_counter() - t) * 1000, r.status_code)
                except Exception:
                    record("login", (time.perf_counter() - t) * 1000, 999)

    threads = [threading.Thread(target=scan_worker, args=(i,)) for i in range(args.scan_users)]
    threads += [threading.Thread(target=login_worker, args=(i,)) for i in range(args.login_users)]
    threads += [threading.Thread(target=search_worker, args=(i,)) for i in range(args.search_users)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    budgets = {"barcode": args.barcode_p95_ms, "login": args.login_p95_ms, "search": args.search_p95_ms}
    ok = True
    print(f"{'endpoint':10} {'reqs':>7} {'5xx/exc':>8} {'rps':>7} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>9}  statuses")
    for name in ("barcode", "login", "search"):
        v = lat[name]
        if not v:
            continue
        p95 = pct(v, 95)
        bad = errs[name] > 0 or p95 > budgets[name]
        ok = ok and not bad
        st = dict(sorted(codes[name].items()))
        mark = "  OVER BUDGET" if bad else ""
        print(f"{name:10} {len(v):>7} {errs[name]:>8} {len(v)/args.seconds:>7.1f} {pct(v,50):>8.1f} {p95:>8.1f} {pct(v,99):>8.1f} {max(v):>9.1f}  {st}{mark}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
