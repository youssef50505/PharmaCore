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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--scan-users", type=int, default=12, help="parallel terminals scanning barcodes")
    ap.add_argument("--login-users", type=int, default=8, help="parallel workers logging in nonstop")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--meds", type=int, default=5000, help="PERF barcode range loaded by perf_seed.sql")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--barcode-p95-ms", type=float, default=500)
    ap.add_argument("--login-p95-ms", type=float, default=3000)
    args = ap.parse_args()

    with httpx.Client(base_url=args.base, timeout=30) as c:
        r = c.post("/api/auth/login", json={"username": args.username, "password": args.password})
        r.raise_for_status()
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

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
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    budgets = {"barcode": args.barcode_p95_ms, "login": args.login_p95_ms}
    ok = True
    print(f"{'endpoint':10} {'reqs':>7} {'5xx/exc':>8} {'rps':>7} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>9}  statuses")
    for name in ("barcode", "login"):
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
